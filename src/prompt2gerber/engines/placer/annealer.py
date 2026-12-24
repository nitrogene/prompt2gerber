"""Collision-free simulated annealing PCB placer (inspired by OBD2 pcb-placer).

KB references: `dfm-001` (edge clearance), `dfm-002` (courtyard margin), `dfm-004` (mounting holes/keepouts), `dfm-005` (single- vs. double-sided reflow), `power-001` (per-IC decoupling), `if-002` (in-line ESD), `if-006` (RF keepouts), `if-007` (discrete RF inline chain).
"""

from __future__ import annotations

import math
import os
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from prompt2gerber.engines.placer.emc_physics import (
    decoupling_effective_inductance_nh,
    electric_field_coupling,
    in_line_path_metrics,
    magnetic_field_coupling,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    min_distance_to_polygon_edges,
    point_in_polygon,
    rotate_vector,
)
from prompt2gerber.fabricators import FabricatorProfile, get_fabricator_profile
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas import BoardConstraints, PcbManifest
from prompt2gerber.schemas.constraints import collect_high_speed_nets

_DFM_002 = get_rule_thresholds(
    "dfm-002",
    {"default_courtyard_margin_mm": 0.25, "min_courtyard_gap_mm": 0.15},
)
_DFM_005 = get_rule_thresholds("dfm-005", {"bottom_passive_penalty": 5.0})
_POWER_001 = get_rule_thresholds(
    "power-001",
    {"max_trace_to_cap_mm": 3.0, "inner_pull_weight": 2.0},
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
        if len(comp.pads) >= 4 and not ref.upper().startswith(("J", "SW", "K", "TP"))
    ]
    decoupling_groups: list[tuple[str, list[str]]] = []
    decoupling_pads: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] = {}
    for ref, comp in snapshot.components.items():
        if not ref.upper().startswith("C") or len(comp.pads) != 2:
            continue
        nets = comp_nets.get(ref, set())
        has_gnd = any(n.upper() in plane_set or n.upper() == "GND" for n in nets)
        rail_nets = [n for n in nets if n.upper() not in plane_set and n.upper() != "GND"]
        if not has_gnd or len(rail_nets) != 1:
            continue
        rail = rail_nets[0]
        explicit_near = [
            ic for ic in (component_near or {}).get(ref, [])
            if ic != ref and ic in snapshot.components
        ]
        target_ics = explicit_near or [
            ic for ic in ic_refs if ic != ref and rail in comp_nets.get(ic, set())
        ]
        if target_ics:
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
    )


@dataclass(frozen=True)
class PlacementResult:
    """Optimized component placements and summary metrics."""

    placements: dict[str, dict[str, float | str]]
    hpwl_mm: float
    overlaps: int
    out_of_bounds: int
    cost: float = 0.0


def _component_half_extents(
    comp: ComponentGeometry,
    rot_deg: float,
    manifest: PcbManifest | None = None,
    routing_margin_mm: float = 0.0,
) -> tuple[float, float]:
    """Compute half-width and half-height (mm) including courtyard and escape margin."""
    escape = (
        routing_margin_mm * min(1.5, 0.25 + len(comp.pads) / 16.0)
        if routing_margin_mm > 0.0
        else 0.0
    )
    if manifest and comp.designator in manifest.components:
        pkg_name = manifest.components[comp.designator].package
        if pkg_name in manifest.packages:
            pkg = manifest.packages[pkg_name]
            margin = pkg.courtyard_margin_mm or float(
                _DFM_002.get("default_courtyard_margin_mm", 0.25)
            )
            w = max(pkg.width_mm + 2 * margin, comp.courtyard_w_mm) + 2 * escape
            h = max(pkg.length_mm + 2 * margin, comp.courtyard_h_mm) + 2 * escape
            if round(rot_deg) % 180 == 90:
                return h / 2.0, w / 2.0
            return w / 2.0, h / 2.0

    if not comp.pads:
        w = max(3.0, comp.courtyard_w_mm) + 2 * escape
        h = max(3.0, comp.courtyard_h_mm) + 2 * escape
        if round(rot_deg) % 180 == 90:
            return h / 2.0, w / 2.0
        return w / 2.0, h / 2.0

    xs = [p.dx_0_mm for p in comp.pads]
    ys = [p.dy_0_mm for p in comp.pads]
    max_pad_w = max((p.width_mm for p in comp.pads), default=0.6)
    max_pad_h = max((p.height_mm for p in comp.pads), default=0.6)
    w = max((max(xs) - min(xs)) + max_pad_w + 0.8, comp.courtyard_w_mm) + 2 * escape
    h = max((max(ys) - min(ys)) + max_pad_h + 0.8, comp.courtyard_h_mm) + 2 * escape
    if round(rot_deg) % 180 == 90:
        return h / 2.0, w / 2.0
    return w / 2.0, h / 2.0


def _component_box_offsets(
    comp: ComponentGeometry,
    rot_deg: float,
    manifest: PcbManifest | None = None,
    routing_margin_mm: float = 0.0,
) -> tuple[float, float, float, float]:
    """Return `(dx0, dy0, dx1, dy1)` offsets from origin, honoring asymmetric courtyards."""
    if comp.courtyard_bounds_mm is not None:
        escape = (
            routing_margin_mm * min(1.5, 0.25 + len(comp.pads) / 16.0)
            if routing_margin_mm > 0.0
            else 0.0
        )
        bx0, by0, bx1, by1 = comp.courtyard_bounds_mm
        rxs: list[float] = []
        rys: list[float] = []
        for cx, cy in ((bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)):
            rx, ry = rotate_vector(cx, cy, rot_deg)
            rxs.append(rx)
            rys.append(ry)
        rx0, ry0, rx1, ry1 = min(rxs), min(rys), max(rxs), max(rys)
        if manifest and comp.designator in manifest.components:
            pkg_name = manifest.components[comp.designator].package
            if pkg_name in manifest.packages:
                pkg = manifest.packages[pkg_name]
                margin = pkg.courtyard_margin_mm or float(
                    _DFM_002.get("default_courtyard_margin_mm", 0.25)
                )
                req_w = pkg.width_mm + 2 * margin
                req_h = pkg.length_mm + 2 * margin
                if round(rot_deg) % 180 == 90:
                    req_w, req_h = req_h, req_w
                if req_w > (rx1 - rx0):
                    pad_x = (req_w - (rx1 - rx0)) / 2.0
                    rx0 -= pad_x
                    rx1 += pad_x
                if req_h > (ry1 - ry0):
                    pad_y = (req_h - (ry1 - ry0)) / 2.0
                    ry0 -= pad_y
                    ry1 += pad_y
        return (rx0 - escape, ry0 - escape, rx1 + escape, ry1 + escape)

    hx, hy = _component_half_extents(comp, rot_deg, manifest, routing_margin_mm=routing_margin_mm)
    return (-hx, -hy, hx, hy)


def _hole_diameter_mm(hole: dict[str, Any]) -> float:
    """Return effective mounting-hole keepout diameter from `diameter_mm`, `pad_mm`, or `drill_mm`."""
    vals = [float(hole[k]) for k in ("diameter_mm", "pad_mm", "drill_mm") if hole.get(k) is not None]
    return max(vals) if vals else 3.0


def _collect_obstacle_rects(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
) -> list[tuple[float, float, float, float]]:
    """Collect keepout rectangles and mounting-hole exclusion boxes."""
    rects: list[tuple[float, float, float, float]] = list(snapshot.keepout_rects)
    for kz in constraints.keepout_zones:
        if all(k in kz for k in ("x_mm", "y_mm", "width_mm", "height_mm")):
            x0, y0 = float(kz["x_mm"]), float(kz["y_mm"])
            rects.append((x0, y0, x0 + float(kz["width_mm"]), y0 + float(kz["height_mm"])))
        elif all(k in kz for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm")):
            x0, x1 = sorted((float(kz["x1_mm"]), float(kz["x2_mm"])))
            y0, y1 = sorted((float(kz["y1_mm"]), float(kz["y2_mm"])))
            rects.append((x0, y0, x1, y1))

    for hole in constraints.board.mounting_holes:
        hx = hole.get("x_mm")
        hy = hole.get("y_mm")
        if hx is not None and hy is not None:
            r = _hole_diameter_mm(hole) / 2.0 + 0.75
            rects.append((float(hx) - r, float(hy) - r, float(hx) + r, float(hy) + r))
    return rects


def _component_layer(comp: ComponentGeometry, constraints: BoardConstraints) -> int:
    """Return `1` for top (`F.Cu`) or `2` for bottom (`B.Cu`)."""
    anchor = constraints.anchors.get(comp.designator)
    if anchor is not None and str(anchor.side).lower() == "bottom":
        return 2
    side_ov = constraints.side_overrides.get(comp.designator)
    if side_ov == "bottom":
        return 2
    if side_ov == "top":
        return 1
    return 2 if comp.layer == 2 else 1


def _is_through_hole(comp: ComponentGeometry) -> bool:
    return any(p.drill_mm > 0.0 for p in comp.pads)


def _polygon_area(polygon: list[list[float]]) -> float:
    """Return signed shoelace area of a 2D polygon."""
    n = len(polygon)
    if n < 3:
        return 0.0
    area = 0.0
    for i in range(n):
        x1, y1 = polygon[i][0], polygon[i][1]
        x2, y2 = polygon[(i + 1) % n][0], polygon[(i + 1) % n][1]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def _segment_intersects_rect(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    rx0: float,
    ry0: float,
    rx1: float,
    ry1: float,
) -> bool:
    """Return True if segment `(ax, ay)-(bx, by)` intersects axis-aligned rectangle."""
    if max(ax, bx) < rx0 or min(ax, bx) > rx1 or max(ay, by) < ry0 or min(ay, by) > ry1:
        return False
    dx = bx - ax
    dy = by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - rx0), (dx, rx1 - ax), (-dy, ay - ry0), (dy, ry1 - ay)):
        if p == 0.0:
            if q < 0.0:
                return False
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return False
                t0 = max(t0, r)
            else:
                if r < t0:
                    return False
                t1 = min(t1, r)
    return t0 <= t1


def find_fixed_constraint_conflicts(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None = None,
    net_names: set[str] | None = None,
) -> list[str]:
    """Validate `constraints.json` geometry, cross-references, and fixed anchor/hole conflicts."""
    conflicts: list[str] = []
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    outline_poly = constraints.board.outline_polygon_mm

    if outline_poly is not None and (len(outline_poly) < 3 or _polygon_area(outline_poly) <= 1e-3):
        conflicts.append("outline_polygon_mm must have >= 3 vertices and non-zero area")

    for ref in constraints.anchors:
        if ref not in snapshot.components:
            conflicts.append(f"anchor '{ref}' does not exist in netlist.json")

    known_nets = net_names if net_names is not None else set(snapshot.nets.keys())
    if known_nets:
        for pnet in constraints.plane_nets:
            if pnet not in known_nets:
                conflicts.append(f"plane_net '{pnet}' does not exist in netlist.json")
        for pair in constraints.differential_pairs:
            if pair.p not in known_nets:
                conflicts.append(f"differential_pair '{pair.p}/{pair.n}' net '{pair.p}' does not exist in netlist.json")
            if pair.n not in known_nets:
                conflicts.append(f"differential_pair '{pair.p}/{pair.n}' net '{pair.n}' does not exist in netlist.json")

    fab_profile: FabricatorProfile | None = None
    if constraints.fabricator_profile:
        try:
            fab_profile = get_fabricator_profile(constraints.fabricator_profile)
        except ValueError as exc:
            conflicts.append(str(exc))

    if (
        fab_profile is not None
        and constraints.board.edge_clearance_mm is not None
        and constraints.board.edge_clearance_mm < fab_profile.min_edge_clearance_mm
    ):
        conflicts.append(
            f"board.edge_clearance_mm={constraints.board.edge_clearance_mm} is below "
            f"{fab_profile.display_name} minimum ({fab_profile.min_edge_clearance_mm}mm)"
        )

    min_tw = fab_profile.min_track_width_mm if fab_profile is not None else 0.10
    min_cl = fab_profile.min_clearance_mm if fab_profile is not None else 0.10
    tw_label = f"{fab_profile.display_name} minimum ({min_tw}mm)" if fab_profile else "0.10mm"
    cl_label = f"{fab_profile.display_name} minimum ({min_cl}mm)" if fab_profile else "0.10mm"

    for cls_name, cfg in constraints.net_classes.items():
        if not isinstance(cfg, dict):
            continue
        raw_tw = cfg.get("track_width_mm")
        if raw_tw is None:
            raw_tw = cfg.get("width_mm")
        tw = float(raw_tw if raw_tw is not None else 0.25)
        raw_cl = cfg.get("clearance_mm")
        cl = float(raw_cl if raw_cl is not None else 0.20)
        if tw < min_tw:
            conflicts.append(f"net_class '{cls_name}' track_width_mm={tw} is below {tw_label}")
        if cl < min_cl:
            conflicts.append(f"net_class '{cls_name}' clearance_mm={cl} is below {cl_label}")

    fixed_refs = [
        ref
        for ref, comp in snapshot.components.items()
        if ref in constraints.anchors or comp.locked
    ]
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for ref in fixed_refs:
        comp = snapshot.components[ref]
        anchor = constraints.anchors.get(ref)
        cx = anchor.x_mm if anchor is not None else comp.x_mm
        cy = anchor.y_mm if anchor is not None else comp.y_mm
        rot = anchor.rot_deg if anchor is not None else comp.rotation
        dx0, dy0, dx1, dy1 = _component_box_offsets(comp, rot, manifest)
        boxes[ref] = (cx + dx0, cy + dy0, cx + dx1, cy + dy1)

    layers = {ref: _component_layer(snapshot.components[ref], constraints) for ref in fixed_refs}
    tht = {ref: _is_through_hole(snapshot.components[ref]) for ref in fixed_refs}

    edge_cl = (
        constraints.board.edge_clearance_mm
        if constraints.board.edge_clearance_mm is not None
        else 0.5
    )
    use_poly = bool(outline_poly and len(outline_poly) >= 3 and _polygon_area(outline_poly) > 1e-3)
    for ref in fixed_refs:
        comp = snapshot.components[ref]
        if "mountinghole" in comp.footprint.lower() or (not comp.footprint and ref.startswith("MH")) or not comp.pads:
            continue
        anchor = constraints.anchors.get(ref)
        is_edge_flush = bool(anchor is not None and anchor.edge_flush)
        cx = anchor.x_mm if anchor is not None else comp.x_mm
        cy = anchor.y_mm if anchor is not None else comp.y_mm
        rot = anchor.rot_deg if anchor is not None else comp.rotation
        swap_axes = round(rot) % 180 == 90
        for pad in comp.pads:
            dx, dy = rotate_vector(pad.dx_0_mm, pad.dy_0_mm, rot)
            px, py = cx + dx, cy + dy
            if is_edge_flush:
                outside = (
                    not point_in_polygon(px, py, outline_poly)
                    if (use_poly and outline_poly is not None)
                    else (px < -1e-4 or py < -1e-4 or px > w_mm + 1e-4 or py > h_mm + 1e-4)
                )
                if outside:
                    conflicts.append(
                        f"edge_flush anchor '{ref}' has pad '{pad.number}' outside board outline "
                        f"({px:.2f}, {py:.2f})"
                    )
                    break
                continue
            pw_h = (pad.height_mm if swap_axes else pad.width_mm) / 2.0
            ph_h = (pad.width_mm if swap_axes else pad.height_mm) / 2.0
            if use_poly and outline_poly is not None:
                if (
                    not point_in_polygon(px, py, outline_poly)
                    or min_distance_to_polygon_edges(px, py, outline_poly) - max(pw_h, ph_h)
                    < edge_cl - 1e-4
                ):
                    conflicts.append(
                        f"anchor '{ref}' pad '{pad.number}' violates edge_clearance_mm={edge_cl}"
                    )
                    break
            elif (
                px - pw_h < edge_cl - 1e-4
                or py - ph_h < edge_cl - 1e-4
                or px + pw_h > w_mm - edge_cl + 1e-4
                or py + ph_h > h_mm - edge_cl + 1e-4
            ):
                conflicts.append(
                    f"anchor '{ref}' pad '{pad.number}' violates edge_clearance_mm={edge_cl}"
                )
                break

    courtyard_margin = float(_DFM_002.get("min_courtyard_gap_mm", 0.15))
    for i in range(len(fixed_refs)):
        ri = fixed_refs[i]
        ax0, ay0, ax1, ay1 = boxes[ri]
        for j in range(i + 1, len(fixed_refs)):
            rj = fixed_refs[j]
            if layers[ri] != layers[rj] and not (tht[ri] or tht[rj]):
                continue
            bx0, by0, bx1, by1 = boxes[rj]
            if min(ax1, bx1) > max(ax0, bx0) - courtyard_margin and min(ay1, by1) > max(ay0, by0) - courtyard_margin:
                conflicts.append(
                    f"anchor '{ri}' overlaps anchor '{rj}' (min {courtyard_margin:.2f}mm courtyard gap)"
                )

    parsed_holes: list[tuple[str, float, float, float]] = []
    for idx, hole in enumerate(constraints.board.mounting_holes, start=1):
        raw_x = hole.get("x_mm")
        raw_y = hole.get("y_mm")
        if raw_x is None or raw_y is None:
            continue
        fx, fy, fd = float(raw_x), float(raw_y), _hole_diameter_mm(hole)
        hr = fd / 2.0
        hole_label = str(hole.get("id") or f"MH{idx}")
        if use_poly and outline_poly is not None:
            if not point_in_polygon(fx, fy, outline_poly) or min_distance_to_polygon_edges(fx, fy, outline_poly) < hr:
                conflicts.append(f"mounting hole '{hole_label}' is outside board outline")
        elif fx < hr or fy < hr or fx > w_mm - hr or fy > h_mm - hr:
            conflicts.append(f"mounting hole '{hole_label}' is outside board bounds")

        for prev_label, px, py, pr in parsed_holes:
            if math.hypot(fx - px, fy - py) < (hr + pr):
                conflicts.append(f"mounting hole '{hole_label}' overlaps '{prev_label}'")
        parsed_holes.append((hole_label, fx, fy, hr))

        r = hr + 0.5
        hx0, hy0, hx1, hy1 = fx - r, fy - r, fx + r, fy + r
        for kz in constraints.keepout_zones:
            if all(k in kz for k in ("x_mm", "y_mm", "width_mm", "height_mm")):
                kx0, ky0 = float(kz["x_mm"]), float(kz["y_mm"])
                kx1, ky1 = kx0 + float(kz["width_mm"]), ky0 + float(kz["height_mm"])
            elif all(k in kz for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm")):
                kx0, kx1 = sorted((float(kz["x1_mm"]), float(kz["x2_mm"])))
                ky0, ky1 = sorted((float(kz["y1_mm"]), float(kz["y2_mm"])))
            else:
                continue
            if min(kx1, hx1) > max(kx0, hx0) and min(ky1, hy1) > max(ky0, hy0):
                conflicts.append(
                    f"mounting hole '{hole_label}' overlaps keepout zone "
                    f"({kx0:.1f},{ky0:.1f})-({kx1:.1f},{ky1:.1f})"
                )
        for ref in fixed_refs:
            comp = snapshot.components[ref]
            if "mountinghole" in comp.footprint.lower() or (not comp.footprint and ref.startswith("MH")):
                anchor = constraints.anchors.get(ref)
                cx = anchor.x_mm if anchor is not None else comp.x_mm
                cy = anchor.y_mm if anchor is not None else comp.y_mm
                if math.hypot(cx - fx, cy - fy) <= 0.5:
                    continue
            ax0, ay0, ax1, ay1 = boxes[ref]
            if min(ax1, hx1) > max(ax0, hx0) and min(ay1, hy1) > max(ay0, hy0):
                conflicts.append(f"anchor '{ref}' overlaps mounting hole '{hole_label}'")

    if len(snapshot.components) >= 4:
        board_area = _polygon_area(outline_poly) if (use_poly and outline_poly is not None) else (w_mm * h_mm)
        top_area = 0.0
        bottom_area = 0.0
        for ref, comp in snapshot.components.items():
            dx0, dy0, dx1, dy1 = _component_box_offsets(comp, comp.rotation, manifest)
            c_area = max(0.0, dx1 - dx0) * max(0.0, dy1 - dy0)
            if _component_layer(comp, constraints) == 2 and not _is_through_hole(comp):
                bottom_area += c_area
            else:
                top_area += c_area
        if board_area > 0.0 and (top_area > board_area * 0.95 or bottom_area > board_area * 0.95):
            conflicts.append(
                f"board area saturated (top={top_area:.0f}mm2, bottom={bottom_area:.0f}mm2, board={board_area:.0f}mm2)"
            )

    return conflicts


def _is_bottom_eligible_passive(
    ref: str,
    comp: ComponentGeometry,
    constraints: BoardConstraints,
) -> bool:
    """Return True if `comp` is a movable 2-pin SMD passive eligible for `B.Cu` placement."""
    if ref in constraints.anchors or comp.locked or _is_through_hole(comp):
        return False
    return ref[:1].upper() in {"R", "C", "L"} or len(comp.pads) == 2


def _compute_box_and_oob(
    ref: str,
    x: float,
    y: float,
    rot: float,
    comp: ComponentGeometry,
    manifest: PcbManifest | None,
    routing_margin_mm: float,
    extents_cache: dict[tuple[str, int], tuple[float, float, float, float]] | None,
    w_mm: float,
    h_mm: float,
    clearance: float,
    outline_poly: list[list[float]] | None,
    use_poly: bool,
) -> tuple[tuple[float, float, float, float], int, float]:
    """Compute `(box, is_oob, oob_penalty)` for a single component pose."""
    cache_key = (ref, round(rot) % 360)
    if extents_cache is not None and cache_key in extents_cache:
        dx0, dy0, dx1, dy1 = extents_cache[cache_key]
    else:
        dx0, dy0, dx1, dy1 = _component_box_offsets(
            comp,
            rot,
            manifest,
            routing_margin_mm=max(0.15, routing_margin_mm),
        )
    x0, y0, x1, y1 = x + dx0, y + dy0, x + dx1, y + dy1
    box = (x0, y0, x1, y1)
    if use_poly and outline_poly is not None:
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        corner_penalty = 0.0
        for cx, cy in corners:
            if not point_in_polygon(cx, cy, outline_poly):
                corner_penalty += max(0.5, min_distance_to_polygon_edges(cx, cy, outline_poly))
            else:
                edge_dist = min_distance_to_polygon_edges(cx, cy, outline_poly)
                if edge_dist < clearance:
                    corner_penalty += clearance - edge_dist

        rx0, ry0, rx1, ry1 = x0 - clearance, y0 - clearance, x1 + clearance, y1 + clearance
        n_poly = len(outline_poly)
        edge_crossings = sum(
            1
            for i in range(n_poly)
            if _segment_intersects_rect(
                outline_poly[i][0],
                outline_poly[i][1],
                outline_poly[(i + 1) % n_poly][0],
                outline_poly[(i + 1) % n_poly][1],
                rx0,
                ry0,
                rx1,
                ry1,
            )
        )
        if corner_penalty > 0.0 or edge_crossings > 0:
            return box, 1, corner_penalty + edge_crossings * max(1.0, clearance * 2.0)
        return box, 0, 0.0
    if x0 < clearance or y0 < clearance or x1 > w_mm - clearance or y1 > h_mm - clearance:
        pen = (
            max(0.0, clearance - x0)
            + max(0.0, clearance - y0)
            + max(0.0, x1 - (w_mm - clearance))
            + max(0.0, y1 - (h_mm - clearance))
        )
        return box, 1, pen
    return box, 0, 0.0


def _evaluate(
    state: dict[str, tuple[float, float, float]],
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None,
    routing_margin_mm: float = 0.0,
    extents_cache: dict[tuple[str, int], tuple[float, float, float, float]] | None = None,
    layers_override: dict[str, int] | None = None,
    emc_targets: _EmcTargets | None = None,
) -> tuple[float, float, int, int]:
    """Evaluate `(cost, hpwl_mm, overlaps, out_of_bounds)` for a placement state."""
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    clearance = constraints.board.edge_clearance_mm or 0.5

    boxes: dict[str, tuple[float, float, float, float]] = {}
    out_of_bounds = 0
    oob_penalty = 0.0

    outline_poly = constraints.board.outline_polygon_mm
    use_poly = bool(outline_poly and len(outline_poly) >= 3)

    for ref, (x, y, rot) in state.items():
        box, is_oob, pen = _compute_box_and_oob(
            ref,
            x,
            y,
            rot,
            snapshot.components[ref],
            manifest,
            routing_margin_mm,
            extents_cache,
            w_mm,
            h_mm,
            clearance,
            outline_poly,
            use_poly,
        )
        boxes[ref] = box
        out_of_bounds += is_oob
        oob_penalty += pen

    overlaps = 0
    overlap_area = 0.0
    refs = list(boxes.keys())
    layers = (
        layers_override
        if layers_override is not None
        else {ref: _component_layer(snapshot.components[ref], constraints) for ref in refs}
    )
    tht = {ref: _is_through_hole(snapshot.components[ref]) for ref in refs}
    for i in range(len(refs)):
        ri = refs[i]
        ax0, ay0, ax1, ay1 = boxes[ri]
        for j in range(i + 1, len(refs)):
            rj = refs[j]
            if layers[ri] != layers[rj] and not (tht[ri] or tht[rj]):
                continue
            bx0, by0, bx1, by1 = boxes[rj]
            dx = min(ax1, bx1) - max(ax0, bx0)
            dy = min(ay1, by1) - max(ay0, by0)
            if dx > 0.0 and dy > 0.0:
                overlaps += 1
                overlap_area += dx * dy

    obstacle_rects = _collect_obstacle_rects(snapshot, constraints)
    if obstacle_rects:
        for ref, (ax0, ay0, ax1, ay1) in boxes.items():
            if ref in constraints.anchors or snapshot.components[ref].locked:
                continue
            for kx0, ky0, kx1, ky1 in obstacle_rects:
                dx = min(ax1, kx1) - max(ax0, kx0)
                dy = min(ay1, ky1) - max(ay0, ky0)
                if dx > 0.0 and dy > 0.0:
                    overlaps += 1
                    overlap_area += dx * dy

    # Pad-to-pad Half-Perimeter Wire Length (HPWL) + weighted cost + 5mm grid congestion
    plane_nets = set(constraints.plane_nets)
    pad_offsets = emc_targets.pad_offsets if emc_targets is not None else {}
    net_weights = emc_targets.net_weights if emc_targets is not None else {}
    hpwl = 0.0
    weighted_hpwl = 0.0
    cell_size = 5.0
    grid_counts: dict[tuple[int, int], int] = {}
    for net_name, conns in snapshot.nets.items():
        if net_name in plane_nets or len(conns) < 2:
            continue
        xs: list[float] = []
        ys: list[float] = []
        for ref, pin in conns:
            if ref not in state:
                continue
            rx, ry, rrot = state[ref]
            dx, dy = pad_offsets.get((ref, str(pin), round(rrot) % 360), (0.0, 0.0))
            xs.append(rx + dx)
            ys.append(ry + dy)
        if len(xs) >= 2:
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            net_hpwl = (max_x - min_x) + (max_y - min_y)
            hpwl += net_hpwl
            weighted_hpwl += net_weights.get(net_name, 1.0) * net_hpwl
            gx0, gx1 = int(min_x // cell_size), int(max_x // cell_size)
            gy0, gy1 = int(min_y // cell_size), int(max_y // cell_size)
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    grid_counts[(gx, gy)] = grid_counts.get((gx, gy), 0) + 1

    cell_capacity = 6 * max(1, constraints.board.layers // 2)
    congestion_penalty = sum(
        (cnt - cell_capacity) ** 2 for cnt in grid_counts.values() if cnt > cell_capacity
    )

    bottom_penalty = float(_DFM_005.get("bottom_passive_penalty", 5.0)) * sum(
        1 for ref, lyr in layers.items() if lyr == 2 and ref not in constraints.anchors
    )

    emc_penalty = 0.0
    if emc_targets is not None:
        max_cap_dist = float(_POWER_001.get("max_trace_to_cap_mm", 3.0))
        inner_pull_w = float(_POWER_001.get("inner_pull_weight", 2.0))
        for c_ref, target_ics in emc_targets.decoupling_groups:
            if c_ref not in state:
                continue
            dists = [
                _decoupling_pad_distance_mm(
                    c_ref,
                    u_ref,
                    state,
                    emc_targets.pad_offsets,
                    emc_targets.decoupling_pads,
                )
                for u_ref in target_ics
                if u_ref in state
            ]
            if dists:
                emc_penalty += _eval_decoupling_cost_val(min(dists), max_cap_dist, inner_pull_w)
        for l1, l2 in emc_targets.inductor_pairs:
            if l1 in state and l2 in state:
                d = math.hypot(state[l1][0] - state[l2][0], state[l1][1] - state[l2][1])
                emc_penalty += 5.0 * magnetic_field_coupling(d, state[l1][2], state[l2][2])
        for agg, vic, min_d in emc_targets.separation_rules:
            if agg in state and vic in state:
                d = math.hypot(state[agg][0] - state[vic][0], state[agg][1] - state[vic][1])
                if d < min_d:
                    emc_penalty += 50.0 * (min_d - d) + 10.0 * electric_field_coupling(
                        d, min_dist_mm=min_d
                    )
        for members, max_span in emc_targets.rigid_groups:
            emc_penalty += _eval_rigid_group_cost(members, max_span, state)
        for refs_a, refs_b in emc_targets.domain_pairs:
            emc_penalty += _eval_domain_pair_cost(refs_a, refs_b, state)
        for pair_a, pair_b in emc_targets.bus_crossings:
            emc_penalty += _eval_bus_crossing_cost(pair_a, pair_b, state)
        for esd_ref, conn_ref, ic_ref in emc_targets.esd_inline:
            emc_penalty += _eval_esd_inline_cost(esd_ref, conn_ref, ic_ref, state)
        for chain in emc_targets.rf_chains:
            emc_penalty += _eval_rf_chain_cost(chain, state)

    cost = (
        weighted_hpwl
        + 2000.0 * overlap_area
        + 200.0 * overlaps
        + 1000.0 * oob_penalty
        + 2.0 * congestion_penalty
        + bottom_penalty
        + emc_penalty
    )
    return cost, hpwl, overlaps, out_of_bounds


class _IncrementalEvaluator:
    """Exact O(N + deg) incremental delta-cost evaluator matching `_evaluate()`."""

    def __init__(
        self,
        state: dict[str, tuple[float, float, float]],
        snapshot: BoardGeometrySnapshot,
        constraints: BoardConstraints,
        manifest: PcbManifest | None,
        routing_margin_mm: float,
        extents_cache: dict[tuple[str, int], tuple[float, float, float, float]] | None,
        layers: dict[str, int],
        emc_targets: _EmcTargets,
    ) -> None:
        self.state = state
        self.snapshot = snapshot
        self.constraints = constraints
        self.manifest = manifest
        self.routing_margin_mm = routing_margin_mm
        self.extents_cache = extents_cache
        self.layers = layers
        self.emc_targets = emc_targets

        self.w_mm = constraints.board.width_mm
        self.h_mm = constraints.board.height_mm
        self.clearance = constraints.board.edge_clearance_mm or 0.5
        self.outline_poly = constraints.board.outline_polygon_mm
        self.use_poly = bool(self.outline_poly and len(self.outline_poly) >= 3)
        self.obstacle_rects = _collect_obstacle_rects(snapshot, constraints)
        self.bottom_weight = float(_DFM_005.get("bottom_passive_penalty", 5.0))
        self.max_cap_dist = float(_POWER_001.get("max_trace_to_cap_mm", 3.0))
        self.inner_pull_w = float(_POWER_001.get("inner_pull_weight", 2.0))

        self.refs = list(state.keys())
        self.ref_idx = {ref: idx for idx, ref in enumerate(self.refs)}
        n = len(self.refs)
        self.tht = [_is_through_hole(snapshot.components[ref]) for ref in self.refs]
        self.fixed_obs = [
            (ref in constraints.anchors or snapshot.components[ref].locked) for ref in self.refs
        ]

        self.boxes: list[tuple[float, float, float, float]] = [(0.0, 0.0, 0.0, 0.0)] * n
        self.oob_penalties: list[float] = [0.0] * n
        self.total_oob_penalty = 0.0
        for i, ref in enumerate(self.refs):
            x, y, rot = state[ref]
            box, _is_oob, pen = _compute_box_and_oob(
                ref,
                x,
                y,
                rot,
                snapshot.components[ref],
                manifest,
                routing_margin_mm,
                extents_cache,
                self.w_mm,
                self.h_mm,
                self.clearance,
                self.outline_poly,
                self.use_poly,
            )
            self.boxes[i] = box
            self.oob_penalties[i] = pen
            self.total_oob_penalty += pen

        self.pair_ov_cnt: list[list[int]] = [[0] * n for _ in range(n)]
        self.pair_ov_area: list[list[float]] = [[0.0] * n for _ in range(n)]
        self.obs_ov_cnt: list[int] = [0] * n
        self.obs_ov_area: list[float] = [0.0] * n
        self.total_overlaps = 0
        self.total_overlap_area = 0.0

        for i in range(n):
            ax0, ay0, ax1, ay1 = self.boxes[i]
            li = layers[self.refs[i]]
            ti = self.tht[i]
            for j in range(i + 1, n):
                if li != layers[self.refs[j]] and not (ti or self.tht[j]):
                    continue
                bx0, by0, bx1, by1 = self.boxes[j]
                dx = min(ax1, bx1) - max(ax0, bx0)
                dy = min(ay1, by1) - max(ay0, by0)
                if dx > 0.0 and dy > 0.0:
                    area = dx * dy
                    self.pair_ov_cnt[i][j] = self.pair_ov_cnt[j][i] = 1
                    self.pair_ov_area[i][j] = self.pair_ov_area[j][i] = area
                    self.total_overlaps += 1
                    self.total_overlap_area += area

            if self.obstacle_rects and not self.fixed_obs[i]:
                oc, oa = 0, 0.0
                for kx0, ky0, kx1, ky1 in self.obstacle_rects:
                    dx = min(ax1, kx1) - max(ax0, kx0)
                    dy = min(ay1, ky1) - max(ay0, ky0)
                    if dx > 0.0 and dy > 0.0:
                        oc += 1
                        oa += dx * dy
                self.obs_ov_cnt[i] = oc
                self.obs_ov_area[i] = oa
                self.total_overlaps += oc
                self.total_overlap_area += oa

        # Signal nets & 5mm congestion grid
        plane_nets = set(constraints.plane_nets)
        self.cell_size = 5.0
        self.cell_capacity = 6 * max(1, constraints.board.layers // 2)
        self.net_entries: list[tuple[str, float, list[tuple[str, str]]]] = []
        self.comp_to_nets: dict[str, list[int]] = {ref: [] for ref in self.refs}
        self.net_weighted_hpwl: list[float] = []
        self.net_grid_boxes: list[tuple[int, int, int, int] | None] = []
        self.grid_counts: dict[tuple[int, int], int] = {}
        self.total_weighted_hpwl = 0.0

        for net_name, conns in snapshot.nets.items():
            if net_name in plane_nets or len(conns) < 2:
                continue
            valid_conns = [(r, str(p)) for r, p in conns if r in state]
            if len(valid_conns) < 2:
                continue
            net_idx = len(self.net_entries)
            w = emc_targets.net_weights.get(net_name, 1.0)
            self.net_entries.append((net_name, w, valid_conns))
            seen_refs: set[str] = set()
            for r, _ in valid_conns:
                if r not in seen_refs:
                    seen_refs.add(r)
                    self.comp_to_nets[r].append(net_idx)
            wh, gbox = self._eval_net(valid_conns, w)
            self.net_weighted_hpwl.append(wh)
            self.net_grid_boxes.append(gbox)
            self.total_weighted_hpwl += wh
            if gbox is not None:
                gx0, gx1, gy0, gy1 = gbox
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        self.grid_counts[(gx, gy)] = self.grid_counts.get((gx, gy), 0) + 1

        self.total_congestion = sum(
            (cnt - self.cell_capacity) ** 2
            for cnt in self.grid_counts.values()
            if cnt > self.cell_capacity
        )
        self.total_bottom_penalty = self.bottom_weight * sum(
            1 for ref, lyr in layers.items() if lyr == 2 and ref not in constraints.anchors
        )

        # Pre-index EMC items per component
        self.decoupling_costs: list[float] = []
        self.comp_to_decoupling: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, (c_ref, target_ics) in enumerate(emc_targets.decoupling_groups):
            cost_val = self._eval_decoupling(c_ref, target_ics)
            self.decoupling_costs.append(cost_val)
            if c_ref in self.comp_to_decoupling:
                self.comp_to_decoupling[c_ref].append(idx)
            for u_ref in target_ics:
                if u_ref in self.comp_to_decoupling and u_ref != c_ref:
                    self.comp_to_decoupling[u_ref].append(idx)

        self.inductor_costs: list[float] = []
        self.comp_to_inductors: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, (l1, l2) in enumerate(emc_targets.inductor_pairs):
            cost_val = self._eval_inductor(l1, l2)
            self.inductor_costs.append(cost_val)
            if l1 in self.comp_to_inductors:
                self.comp_to_inductors[l1].append(idx)
            if l2 in self.comp_to_inductors and l2 != l1:
                self.comp_to_inductors[l2].append(idx)

        self.sep_costs: list[float] = []
        self.comp_to_sep: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, (agg, vic, min_d) in enumerate(emc_targets.separation_rules):
            cost_val = self._eval_sep(agg, vic, min_d)
            self.sep_costs.append(cost_val)
            if agg in self.comp_to_sep:
                self.comp_to_sep[agg].append(idx)
            if vic in self.comp_to_sep and vic != agg:
                self.comp_to_sep[vic].append(idx)

        self.rigid_costs: list[float] = []
        self.comp_to_rigid: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, (members, max_span) in enumerate(emc_targets.rigid_groups):
            cost_val = _eval_rigid_group_cost(members, max_span, self.state)
            self.rigid_costs.append(cost_val)
            for m in members:
                if m in self.comp_to_rigid:
                    self.comp_to_rigid[m].append(idx)

        self.domain_costs: list[float] = []
        self.comp_to_domain: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, (refs_a, refs_b) in enumerate(emc_targets.domain_pairs):
            cost_val = _eval_domain_pair_cost(refs_a, refs_b, self.state)
            self.domain_costs.append(cost_val)
            for m in (*refs_a, *refs_b):
                if m in self.comp_to_domain:
                    self.comp_to_domain[m].append(idx)

        self.bus_costs: list[float] = []
        self.comp_to_bus: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, (pair_a, pair_b) in enumerate(emc_targets.bus_crossings):
            cost_val = _eval_bus_crossing_cost(pair_a, pair_b, self.state)
            self.bus_costs.append(cost_val)
            for m in (*pair_a, *pair_b):
                if m in self.comp_to_bus:
                    self.comp_to_bus[m].append(idx)

        self.esd_costs: list[float] = []
        self.comp_to_esd: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, (esd_ref, conn_ref, ic_ref) in enumerate(emc_targets.esd_inline):
            cost_val = _eval_esd_inline_cost(esd_ref, conn_ref, ic_ref, self.state)
            self.esd_costs.append(cost_val)
            for m in (esd_ref, conn_ref, ic_ref):
                if m in self.comp_to_esd:
                    self.comp_to_esd[m].append(idx)

        self.rf_chain_costs: list[float] = []
        self.comp_to_rf_chain: dict[str, list[int]] = {ref: [] for ref in self.refs}
        for idx, chain in enumerate(emc_targets.rf_chains):
            cost_val = _eval_rf_chain_cost(chain, self.state)
            self.rf_chain_costs.append(cost_val)
            for m in chain:
                if m in self.comp_to_rf_chain:
                    self.comp_to_rf_chain[m].append(idx)

        self.total_emc_penalty = (
            sum(self.decoupling_costs)
            + sum(self.inductor_costs)
            + sum(self.sep_costs)
            + sum(self.rigid_costs)
            + sum(self.domain_costs)
            + sum(self.bus_costs)
            + sum(self.esd_costs)
            + sum(self.rf_chain_costs)
        )
        self.cur_cost = self._compute_total_cost()

    def _compute_total_cost(self) -> float:
        return (
            self.total_weighted_hpwl
            + 2000.0 * self.total_overlap_area
            + 200.0 * self.total_overlaps
            + 1000.0 * self.total_oob_penalty
            + 2.0 * self.total_congestion
            + self.total_bottom_penalty
            + self.total_emc_penalty
        )

    def _eval_net(
        self,
        conns: list[tuple[str, str]],
        weight: float,
        override_ref: str | None = None,
        override_pose: tuple[float, float, float] | None = None,
    ) -> tuple[float, tuple[int, int, int, int] | None]:
        pad_offsets = self.emc_targets.pad_offsets
        min_x = float("inf")
        max_x = float("-inf")
        min_y = float("inf")
        max_y = float("-inf")
        for r, pin in conns:
            rx, ry, rrot = (
                override_pose if (override_ref is not None and r == override_ref and override_pose is not None) else self.state[r]
            )
            dx, dy = pad_offsets.get((r, pin, round(rrot) % 360), (0.0, 0.0))
            px = rx + dx
            py = ry + dy
            min_x = min(min_x, px)
            max_x = max(max_x, px)
            min_y = min(min_y, py)
            max_y = max(max_y, py)
        net_hpwl = (max_x - min_x) + (max_y - min_y)
        cs = self.cell_size
        gbox = (int(min_x // cs), int(max_x // cs), int(min_y // cs), int(max_y // cs))
        return weight * net_hpwl, gbox

    def _eval_decoupling(
        self,
        c_ref: str,
        target_ics: list[str],
        override_ref: str | None = None,
        override_pose: tuple[float, float, float] | None = None,
    ) -> float:
        if c_ref not in self.state:
            return 0.0
        best_d = float("inf")
        pad_offsets = self.emc_targets.pad_offsets
        dec_pads = self.emc_targets.decoupling_pads
        for u_ref in target_ics:
            if u_ref not in self.state:
                continue
            d = _decoupling_pad_distance_mm(
                c_ref,
                u_ref,
                self.state,
                pad_offsets,
                dec_pads,
                override_ref=override_ref,
                override_pose=override_pose,
            )
            best_d = min(best_d, d)
        return _eval_decoupling_cost_val(best_d, self.max_cap_dist, self.inner_pull_w)

    def _eval_inductor(
        self,
        l1: str,
        l2: str,
        override_ref: str | None = None,
        override_pose: tuple[float, float, float] | None = None,
    ) -> float:
        if l1 not in self.state or l2 not in self.state:
            return 0.0
        x1, y1, r1 = (
            override_pose if (override_ref == l1 and override_pose is not None) else self.state[l1]
        )
        x2, y2, r2 = (
            override_pose if (override_ref == l2 and override_pose is not None) else self.state[l2]
        )
        return 5.0 * magnetic_field_coupling(math.hypot(x1 - x2, y1 - y2), r1, r2)

    def _eval_sep(
        self,
        agg: str,
        vic: str,
        min_d: float,
        override_ref: str | None = None,
        override_pose: tuple[float, float, float] | None = None,
    ) -> float:
        if agg not in self.state or vic not in self.state:
            return 0.0
        ax, ay, _ = (
            override_pose if (override_ref == agg and override_pose is not None) else self.state[agg]
        )
        vx, vy, _ = (
            override_pose if (override_ref == vic and override_pose is not None) else self.state[vic]
        )
        d = math.hypot(ax - vx, ay - vy)
        if d < min_d:
            return 50.0 * (min_d - d) + 10.0 * electric_field_coupling(d, min_dist_mm=min_d)
        return 0.0

    def evaluate_move(
        self,
        ref: str,
        new_x: float,
        new_y: float,
        new_rot: float,
        new_layer: int,
    ) -> tuple[float, tuple[Any, ...]]:
        """Evaluate candidate move without mutating state; return `(new_cost, commit_token)`."""
        i = self.ref_idx[ref]
        old_layer = self.layers[ref]
        pose = (new_x, new_y, new_rot)

        new_box, _is_oob, new_oob = _compute_box_and_oob(
            ref,
            new_x,
            new_y,
            new_rot,
            self.snapshot.components[ref],
            self.manifest,
            self.routing_margin_mm,
            self.extents_cache,
            self.w_mm,
            self.h_mm,
            self.clearance,
            self.outline_poly,
            self.use_poly,
        )
        delta_oob = new_oob - self.oob_penalties[i]

        ax0, ay0, ax1, ay1 = new_box
        ti = self.tht[i]
        new_pair_updates: list[tuple[int, int, float]] = []
        delta_ov_cnt = 0
        delta_ov_area = 0.0

        row_cnt = self.pair_ov_cnt[i]
        row_area = self.pair_ov_area[i]
        for j in range(len(self.refs)):
            if j == i:
                continue
            if new_layer != self.layers[self.refs[j]] and not (ti or self.tht[j]):
                nc, na = 0, 0.0
            else:
                bx0, by0, bx1, by1 = self.boxes[j]
                dx = min(ax1, bx1) - max(ax0, bx0)
                dy = min(ay1, by1) - max(ay0, by0)
                if dx > 0.0 and dy > 0.0:
                    nc, na = 1, dx * dy
                else:
                    nc, na = 0, 0.0
            oc = row_cnt[j]
            oa = row_area[j]
            if nc != oc or na != oa:
                new_pair_updates.append((j, nc, na))
                delta_ov_cnt += nc - oc
                delta_ov_area += na - oa

        new_obs_cnt, new_obs_area = 0, 0.0
        if self.obstacle_rects and not self.fixed_obs[i]:
            for kx0, ky0, kx1, ky1 in self.obstacle_rects:
                dx = min(ax1, kx1) - max(ax0, kx0)
                dy = min(ay1, ky1) - max(ay0, ky0)
                if dx > 0.0 and dy > 0.0:
                    new_obs_cnt += 1
                    new_obs_area += dx * dy
        delta_ov_cnt += new_obs_cnt - self.obs_ov_cnt[i]
        delta_ov_area += new_obs_area - self.obs_ov_area[i]

        delta_wh = 0.0
        net_updates: list[tuple[int, float, tuple[int, int, int, int] | None]] = []
        grid_deltas: dict[tuple[int, int], int] = {}
        for net_idx in self.comp_to_nets[ref]:
            _, w, conns = self.net_entries[net_idx]
            new_wh, new_gbox = self._eval_net(conns, w, override_ref=ref, override_pose=pose)
            old_wh = self.net_weighted_hpwl[net_idx]
            old_gbox = self.net_grid_boxes[net_idx]
            delta_wh += new_wh - old_wh
            net_updates.append((net_idx, new_wh, new_gbox))
            if new_gbox != old_gbox:
                if old_gbox is not None:
                    gx0, gx1, gy0, gy1 = old_gbox
                    for gx in range(gx0, gx1 + 1):
                        for gy in range(gy0, gy1 + 1):
                            grid_deltas[(gx, gy)] = grid_deltas.get((gx, gy), 0) - 1
                if new_gbox is not None:
                    gx0, gx1, gy0, gy1 = new_gbox
                    for gx in range(gx0, gx1 + 1):
                        for gy in range(gy0, gy1 + 1):
                            grid_deltas[(gx, gy)] = grid_deltas.get((gx, gy), 0) + 1

        delta_cong = 0
        cap = self.cell_capacity
        for cell, dg in grid_deltas.items():
            if dg == 0:
                continue
            old_c = self.grid_counts.get(cell, 0)
            new_c = old_c + dg
            old_p = (old_c - cap) ** 2 if old_c > cap else 0
            new_p = (new_c - cap) ** 2 if new_c > cap else 0
            delta_cong += new_p - old_p

        delta_bottom = 0.0
        if new_layer != old_layer and ref not in self.constraints.anchors:
            delta_bottom = self.bottom_weight if new_layer == 2 else -self.bottom_weight

        delta_emc = 0.0
        dec_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_decoupling[ref]:
            c_ref, target_ics = self.emc_targets.decoupling_groups[idx]
            nv = self._eval_decoupling(c_ref, target_ics, override_ref=ref, override_pose=pose)
            ov = self.decoupling_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                dec_updates.append((idx, nv))

        ind_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_inductors[ref]:
            l1, l2 = self.emc_targets.inductor_pairs[idx]
            nv = self._eval_inductor(l1, l2, override_ref=ref, override_pose=pose)
            ov = self.inductor_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                ind_updates.append((idx, nv))

        sep_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_sep[ref]:
            agg, vic, min_d = self.emc_targets.separation_rules[idx]
            nv = self._eval_sep(agg, vic, min_d, override_ref=ref, override_pose=pose)
            ov = self.sep_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                sep_updates.append((idx, nv))

        rigid_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_rigid[ref]:
            members, max_span = self.emc_targets.rigid_groups[idx]
            nv = _eval_rigid_group_cost(members, max_span, self.state, override_ref=ref, override_pose=pose)
            ov = self.rigid_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                rigid_updates.append((idx, nv))

        domain_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_domain[ref]:
            refs_a, refs_b = self.emc_targets.domain_pairs[idx]
            nv = _eval_domain_pair_cost(refs_a, refs_b, self.state, override_ref=ref, override_pose=pose)
            ov = self.domain_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                domain_updates.append((idx, nv))

        bus_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_bus[ref]:
            pair_a, pair_b = self.emc_targets.bus_crossings[idx]
            nv = _eval_bus_crossing_cost(pair_a, pair_b, self.state, override_ref=ref, override_pose=pose)
            ov = self.bus_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                bus_updates.append((idx, nv))

        esd_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_esd[ref]:
            esd_ref, conn_ref, ic_ref = self.emc_targets.esd_inline[idx]
            nv = _eval_esd_inline_cost(esd_ref, conn_ref, ic_ref, self.state, override_ref=ref, override_pose=pose)
            ov = self.esd_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                esd_updates.append((idx, nv))

        rf_chain_updates: list[tuple[int, float]] = []
        for idx in self.comp_to_rf_chain[ref]:
            chain = self.emc_targets.rf_chains[idx]
            nv = _eval_rf_chain_cost(chain, self.state, override_ref=ref, override_pose=pose)
            ov = self.rf_chain_costs[idx]
            if nv != ov:
                delta_emc += nv - ov
                rf_chain_updates.append((idx, nv))

        new_cost = (
            (self.total_weighted_hpwl + delta_wh)
            + 2000.0 * (self.total_overlap_area + delta_ov_area)
            + 200.0 * (self.total_overlaps + delta_ov_cnt)
            + 1000.0 * (self.total_oob_penalty + delta_oob)
            + 2.0 * (self.total_congestion + delta_cong)
            + (self.total_bottom_penalty + delta_bottom)
            + (self.total_emc_penalty + delta_emc)
        )
        token = (
            i,
            ref,
            pose,
            new_layer,
            new_box,
            new_oob,
            delta_oob,
            new_pair_updates,
            new_obs_cnt,
            new_obs_area,
            delta_ov_cnt,
            delta_ov_area,
            delta_wh,
            net_updates,
            grid_deltas,
            delta_cong,
            delta_bottom,
            delta_emc,
            dec_updates,
            ind_updates,
            sep_updates,
            rigid_updates,
            domain_updates,
            bus_updates,
            esd_updates,
            rf_chain_updates,
            new_cost,
        )
        return new_cost, token

    def commit_move(self, token: tuple[Any, ...]) -> None:
        """Apply a previously evaluated move in O(incident)."""
        (
            i,
            ref,
            pose,
            new_layer,
            new_box,
            new_oob,
            delta_oob,
            new_pair_updates,
            new_obs_cnt,
            new_obs_area,
            delta_ov_cnt,
            delta_ov_area,
            delta_wh,
            net_updates,
            grid_deltas,
            delta_cong,
            delta_bottom,
            delta_emc,
            dec_updates,
            ind_updates,
            sep_updates,
            rigid_updates,
            domain_updates,
            bus_updates,
            esd_updates,
            rf_chain_updates,
            new_cost,
        ) = token

        self.state[ref] = pose
        self.layers[ref] = new_layer
        self.boxes[i] = new_box
        self.oob_penalties[i] = new_oob
        self.total_oob_penalty += delta_oob

        for j, nc, na in new_pair_updates:
            self.pair_ov_cnt[i][j] = self.pair_ov_cnt[j][i] = nc
            self.pair_ov_area[i][j] = self.pair_ov_area[j][i] = na
        self.obs_ov_cnt[i] = new_obs_cnt
        self.obs_ov_area[i] = new_obs_area
        self.total_overlaps += delta_ov_cnt
        self.total_overlap_area += delta_ov_area

        self.total_weighted_hpwl += delta_wh
        for net_idx, new_wh, new_gbox in net_updates:
            self.net_weighted_hpwl[net_idx] = new_wh
            self.net_grid_boxes[net_idx] = new_gbox
        for cell, dg in grid_deltas.items():
            if dg != 0:
                nv = self.grid_counts.get(cell, 0) + dg
                if nv <= 0:
                    self.grid_counts.pop(cell, None)
                else:
                    self.grid_counts[cell] = nv
        self.total_congestion += delta_cong
        self.total_bottom_penalty += delta_bottom
        self.total_emc_penalty += delta_emc
        for idx, nv in dec_updates:
            self.decoupling_costs[idx] = nv
        for idx, nv in ind_updates:
            self.inductor_costs[idx] = nv
        for idx, nv in sep_updates:
            self.sep_costs[idx] = nv
        for idx, nv in rigid_updates:
            self.rigid_costs[idx] = nv
        for idx, nv in domain_updates:
            self.domain_costs[idx] = nv
        for idx, nv in bus_updates:
            self.bus_costs[idx] = nv
        for idx, nv in esd_updates:
            self.esd_costs[idx] = nv
        for idx, nv in rf_chain_updates:
            self.rf_chain_costs[idx] = nv
        self.cur_cost = new_cost


def _format_placements(
    state: dict[str, tuple[float, float, float]],
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    layers_override: dict[str, int] | None = None,
) -> dict[str, dict[str, float | str]]:
    out: dict[str, dict[str, float | str]] = {}
    for ref, v in state.items():
        entry: dict[str, float | str] = {
            "x_mm": round(v[0], 3),
            "y_mm": round(v[1], 3),
            "rot_deg": v[2],
        }
        lyr = (
            layers_override[ref]
            if layers_override is not None and ref in layers_override
            else _component_layer(snapshot.components[ref], constraints)
        )
        if lyr == 2:
            entry["side"] = "bottom"
        out[ref] = entry
    return out


def place_board(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None = None,
    iterations: int = 1500,
    seed: int = 42,
    routing_margin_mm: float = 0.0,
    extra_margins_mm: dict[str, float] | None = None,
    auto_scale_iterations: bool = True,
    allow_bottom_passives: bool = False,
    component_blocks: dict[str, str] | None = None,
    component_near: dict[str, list[str]] | None = None,
    portfolio_seeds: int = 1,
) -> PlacementResult:
    """Optimize non-locked component coordinates using simulated annealing."""
    if portfolio_seeds > 1 and len(snapshot.components) > 2:
        return place_board_portfolio(
            snapshot=snapshot,
            constraints=constraints,
            manifest=manifest,
            iterations=iterations,
            seed=seed,
            routing_margin_mm=routing_margin_mm,
            extra_margins_mm=extra_margins_mm,
            auto_scale_iterations=auto_scale_iterations,
            allow_bottom_passives=allow_bottom_passives,
            component_blocks=component_blocks,
            component_near=component_near,
            num_seeds=portfolio_seeds,
        )
    rng = random.Random(seed)
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    clearance = constraints.board.edge_clearance_mm or 0.5

    extents_cache: dict[tuple[str, int], tuple[float, float, float, float]] = {}
    for ref, comp in snapshot.components.items():
        is_fixed = ref in constraints.anchors or comp.locked
        comp_margin = (
            0.0
            if is_fixed
            else routing_margin_mm + (extra_margins_mm.get(ref, 0.0) if extra_margins_mm else 0.0)
        )
        for r_deg in (0, 90, 180, 270):
            extents_cache[(ref, r_deg)] = _component_box_offsets(
                comp, float(r_deg), manifest, routing_margin_mm=comp_margin
            )

    state: dict[str, tuple[float, float, float]] = {}
    movable: list[str] = []

    for ref, comp in snapshot.components.items():
        if ref in constraints.anchors:
            anchor = constraints.anchors[ref]
            state[ref] = (anchor.x_mm, anchor.y_mm, anchor.rot_deg)
        elif comp.locked:
            state[ref] = (comp.x_mm, comp.y_mm, comp.rotation)
        else:
            state[ref] = (comp.x_mm, comp.y_mm, comp.rotation)
            movable.append(ref)

    # Spread movable components across a clean grid inside valid bounds to avoid stacked starts.
    if movable:
        cols = max(1, math.ceil(math.sqrt(len(movable) * (w_mm / max(1.0, h_mm)))))
        rows = max(1, math.ceil(len(movable) / cols))
        usable_w = max(2.0, w_mm - 2 * (clearance + 2.0))
        usable_h = max(2.0, h_mm - 2 * (clearance + 2.0))
        for idx, ref in enumerate(sorted(movable)):
            comp_margin = routing_margin_mm + (
                extra_margins_mm.get(ref, 0.0) if extra_margins_mm else 0.0
            )
            dx0, dy0, dx1, dy1 = extents_cache.get(
                (ref, round(state[ref][2]) % 360),
                _component_box_offsets(
                    snapshot.components[ref], state[ref][2], manifest, routing_margin_mm=comp_margin
                ),
            )
            gx = (clearance + 2.0) + (idx % cols + 0.5) * (usable_w / cols)
            gy = (clearance + 2.0) + (idx // cols + 0.5) * (usable_h / rows)
            min_x = clearance - dx0
            max_x = max(min_x, w_mm - clearance - dx1)
            min_y = clearance - dy0
            max_y = max(min_y, h_mm - clearance - dy1)
            gx = max(min_x, min(max_x, gx))
            gy = max(min_y, min(max_y, gy))
            state[ref] = (round(gx, 2), round(gy, 2), state[ref][2])

    layers_state = {
        ref: _component_layer(comp, constraints) for ref, comp in snapshot.components.items()
    }
    bottom_eligible = {
        ref
        for ref, comp in snapshot.components.items()
        if allow_bottom_passives
        and ref not in constraints.side_overrides
        and _is_bottom_eligible_passive(ref, comp, constraints)
    }

    emc_targets = _extract_emc_targets(
        snapshot,
        constraints,
        manifest=manifest,
        component_blocks=component_blocks,
        component_near=component_near,
    )

    # Pre-pack movable rigid-group members around their group anchor/first member (KB: `power-004`).
    if movable and emc_targets.rigid_groups:
        movable_set = set(movable)
        for members, max_span in emc_targets.rigid_groups:
            present = [m for m in members if m in state]
            if len(present) < 2:
                continue
            anchor_ref = next((m for m in present if m not in movable_set), present[0])
            ax, ay, _ = state[anchor_ref]
            radius = max(2.5, min(6.0, max_span * 0.25))
            ring_idx = 0
            for m in present:
                if m == anchor_ref or m not in movable_set:
                    continue
                ang = (ring_idx * 2.0 * math.pi) / max(1, len(present) - 1)
                ring_r = radius * (1.0 + 0.45 * (ring_idx // 6))
                dx0, dy0, dx1, dy1 = extents_cache.get(
                    (m, round(state[m][2]) % 360),
                    _component_box_offsets(
                        snapshot.components[m], state[m][2], manifest, routing_margin_mm=routing_margin_mm
                    ),
                )
                min_x = clearance - dx0
                max_x = max(min_x, w_mm - clearance - dx1)
                min_y = clearance - dy0
                max_y = max(min_y, h_mm - clearance - dy1)
                px = max(min_x, min(max_x, ax + ring_r * math.cos(ang)))
                py = max(min_y, min(max_y, ay + ring_r * math.sin(ang)))
                state[m] = (round(px, 2), round(py, 2), state[m][2])
                ring_idx += 1

    # Pre-pack movable decoupling capacitors around their target IC (KB: `power-001`).
    if movable and emc_targets.decoupling_groups:
        movable_set = set(movable)
        rigid_members = {m for members, _ in emc_targets.rigid_groups for m in members}
        cap_ring_count: dict[str, int] = {}
        for c_ref, target_ics in emc_targets.decoupling_groups:
            if c_ref not in movable_set or c_ref in rigid_members or c_ref not in state:
                continue
            ic_ref = next((u for u in target_ics if u in state), None)
            if ic_ref is None:
                continue
            ix, iy, irot = state[ic_ref]
            idx0, idy0, idx1, idy1 = extents_cache.get(
                (ic_ref, round(irot) % 360),
                _component_box_offsets(
                    snapshot.components[ic_ref], irot, manifest, routing_margin_mm=0.0
                ),
            )
            ic_r = max(abs(idx1 - idx0), abs(idy1 - idy0)) * 0.5
            k = cap_ring_count.get(ic_ref, 0)
            cap_ring_count[ic_ref] = k + 1
            ang = k * 0.65
            ring_r = ic_r + 1.8 + 1.8 * (k // 10)
            dx0, dy0, dx1, dy1 = extents_cache.get(
                (c_ref, round(state[c_ref][2]) % 360),
                _component_box_offsets(
                    snapshot.components[c_ref], state[c_ref][2], manifest, routing_margin_mm=routing_margin_mm
                ),
            )
            min_x = clearance - dx0
            max_x = max(min_x, w_mm - clearance - dx1)
            min_y = clearance - dy0
            max_y = max(min_y, h_mm - clearance - dy1)
            px = max(min_x, min(max_x, ix + ring_r * math.cos(ang)))
            py = max(min_y, min(max_y, iy + ring_r * math.sin(ang)))
            state[c_ref] = (round(px, 2), round(py, 2), state[c_ref][2])

    if not movable:
        _, hpwl, overlaps, oob = _evaluate(
            state,
            snapshot,
            constraints,
            manifest,
            routing_margin_mm=routing_margin_mm,
            extents_cache=extents_cache,
            layers_override=layers_state,
            emc_targets=emc_targets,
        )
        return PlacementResult(
            placements=_format_placements(state, snapshot, constraints, layers_override=layers_state),
            hpwl_mm=round(hpwl, 3),
            overlaps=overlaps,
            out_of_bounds=oob,
        )

    effective_iterations = (
        max(iterations, len(movable) * 150) if auto_scale_iterations else iterations
    )

    inc = _IncrementalEvaluator(
        state=state,
        snapshot=snapshot,
        constraints=constraints,
        manifest=manifest,
        routing_margin_mm=routing_margin_mm,
        extents_cache=extents_cache,
        layers=layers_state,
        emc_targets=emc_targets,
    )
    cur_cost = inc.cur_cost
    best_state = dict(state)
    best_layers = dict(layers_state)
    best_cost = cur_cost

    t_start = 20.0
    t_end = 0.05
    for step in range(effective_iterations):
        frac = step / max(1, effective_iterations - 1)
        temp = t_start * ((t_end / t_start) ** frac)

        ref = rng.choice(movable)
        old_x, old_y, old_rot = state[ref]
        old_layer = layers_state[ref]
        dx0, dy0, dx1, dy1 = extents_cache.get(
            (ref, round(old_rot) % 360),
            _component_box_offsets(
                snapshot.components[ref], old_rot, manifest, routing_margin_mm=routing_margin_mm
            ),
        )
        min_x = clearance - dx0
        max_x = max(min_x, w_mm - clearance - dx1)
        min_y = clearance - dy0
        max_y = max(min_y, h_mm - clearance - dy1)

        move_roll = rng.random()
        new_layer = old_layer
        if ref in bottom_eligible and move_roll < 0.12:
            new_x, new_y, new_rot = old_x, old_y, old_rot
            new_layer = 2 if old_layer == 1 else 1
        elif move_roll < 0.25:
            new_rot = rng.choice([0.0, 90.0, 180.0, 270.0])
            new_x, new_y = old_x, old_y
        elif move_roll < 0.40:
            # Global jump to escape flat overlap plateaus inside large footprints.
            new_x = rng.uniform(min_x, max_x)
            new_y = rng.uniform(min_y, max_y)
            new_rot = old_rot
        elif move_roll < 0.50 and inc.comp_to_rigid.get(ref):
            grp_idx = rng.choice(inc.comp_to_rigid[ref])
            members, _ = emc_targets.rigid_groups[grp_idx]
            peers = [state[m] for m in members if m != ref and m in state]
            if peers:
                cx_grp = sum(p[0] for p in peers) / len(peers)
                cy_grp = sum(p[1] for p in peers) / len(peers)
                new_x = max(min_x, min(max_x, cx_grp + rng.uniform(-3.5, 3.5)))
                new_y = max(min_y, min(max_y, cy_grp + rng.uniform(-3.5, 3.5)))
                new_rot = rng.choice([0.0, 90.0, 180.0, 270.0])
            else:
                new_x, new_y, new_rot = old_x, old_y, old_rot
        elif move_roll < 0.56 and inc.comp_to_esd.get(ref):
            esd_idx = rng.choice(inc.comp_to_esd[ref])
            esd_ref, conn_ref, ic_ref = emc_targets.esd_inline[esd_idx]
            if ref == esd_ref and conn_ref in state and ic_ref in state:
                t = rng.uniform(0.15, 0.45)
                jx, jy, _ = state[conn_ref]
                ux, uy, _ = state[ic_ref]
                new_x = max(min_x, min(max_x, jx + t * (ux - jx) + rng.uniform(-2.0, 2.0)))
                new_y = max(min_y, min(max_y, jy + t * (uy - jy) + rng.uniform(-2.0, 2.0)))
                new_rot = rng.choice([0.0, 90.0, 180.0, 270.0])
            else:
                new_x, new_y, new_rot = old_x, old_y, old_rot
        elif move_roll < 0.62 and inc.comp_to_decoupling.get(ref):
            dec_idx = rng.choice(inc.comp_to_decoupling[ref])
            c_ref, target_ics = emc_targets.decoupling_groups[dec_idx]
            ic_candidates = [u for u in target_ics if u in state]
            if ref == c_ref and ic_candidates:
                ux, uy, _ = state[rng.choice(ic_candidates)]
                new_x = max(min_x, min(max_x, ux + rng.uniform(-4.0, 4.0)))
                new_y = max(min_y, min(max_y, uy + rng.uniform(-4.0, 4.0)))
                new_rot = rng.choice([0.0, 90.0, 180.0, 270.0])
            else:
                new_x, new_y, new_rot = old_x, old_y, old_rot
        else:
            step_mm = max(0.5, 6.0 * (1.0 - frac))
            new_x = max(
                min_x,
                min(max_x, old_x + rng.uniform(-step_mm, step_mm)),
            )
            new_y = max(
                min_y,
                min(max_y, old_y + rng.uniform(-step_mm, step_mm)),
            )
            new_rot = old_rot

        cand_x, cand_y = round(new_x, 2), round(new_y, 2)
        new_cost, token = inc.evaluate_move(ref, cand_x, cand_y, new_rot, new_layer)
        delta = new_cost - cur_cost

        if delta <= 0.0 or rng.random() < math.exp(-delta / max(1e-6, temp)):
            inc.commit_move(token)
            cur_cost = new_cost
            if cur_cost < best_cost:
                best_cost = cur_cost
                best_state = dict(state)
                best_layers = dict(layers_state)

    final_cost, final_hpwl, overlaps, oob = _evaluate(
        best_state,
        snapshot,
        constraints,
        manifest,
        routing_margin_mm=routing_margin_mm,
        extents_cache=extents_cache,
        layers_override=best_layers,
        emc_targets=emc_targets,
    )
    return PlacementResult(
        placements=_format_placements(
            best_state, snapshot, constraints, layers_override=best_layers
        ),
        hpwl_mm=round(final_hpwl, 3),
        overlaps=overlaps,
        out_of_bounds=oob,
        cost=round(final_cost, 3),
    )


def place_board_portfolio(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None = None,
    iterations: int = 1500,
    seed: int = 42,
    routing_margin_mm: float = 0.0,
    extra_margins_mm: dict[str, float] | None = None,
    auto_scale_iterations: bool = True,
    allow_bottom_passives: bool = False,
    component_blocks: dict[str, str] | None = None,
    component_near: dict[str, list[str]] | None = None,
    num_seeds: int = 4,
) -> PlacementResult:
    """Run `num_seeds` annealing placements in parallel and return the lowest-cost result."""
    n = max(1, num_seeds)
    if n == 1:
        return place_board(
            snapshot=snapshot,
            constraints=constraints,
            manifest=manifest,
            iterations=iterations,
            seed=seed,
            routing_margin_mm=routing_margin_mm,
            extra_margins_mm=extra_margins_mm,
            auto_scale_iterations=auto_scale_iterations,
            allow_bottom_passives=allow_bottom_passives,
            component_blocks=component_blocks,
            component_near=component_near,
            portfolio_seeds=1,
        )

    def _run_seed(s: int) -> PlacementResult:
        return place_board(
            snapshot=snapshot,
            constraints=constraints,
            manifest=manifest,
            iterations=iterations,
            seed=s,
            routing_margin_mm=routing_margin_mm,
            extra_margins_mm=extra_margins_mm,
            auto_scale_iterations=auto_scale_iterations,
            allow_bottom_passives=allow_bottom_passives,
            component_blocks=component_blocks,
            component_near=component_near,
            portfolio_seeds=1,
        )

    workers = min(n, os.cpu_count() or 4)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        candidates = list(pool.map(_run_seed, [seed + i for i in range(n)]))
    return min(candidates, key=lambda r: (r.overlaps, r.out_of_bounds, r.cost, r.hpwl_mm))
