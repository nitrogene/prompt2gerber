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
    electric_field_coupling,
    magnetic_field_coupling,
)
from prompt2gerber.engines.placer.emc_targets import (
    _decoupling_pad_distance_mm,
    _EmcTargets,
    _eval_bus_crossing_cost,
    _eval_decoupling_cost_val,
    _eval_domain_pair_cost,
    _eval_esd_inline_cost,
    _eval_rf_chain_cost,
    _eval_rigid_group_cost,
    _extract_emc_targets,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    min_distance_to_polygon_edges,
    point_in_polygon,
)
from prompt2gerber.engines.placer.macro_clusters import (
    build_decoupling_clusters,
    compute_cluster_poses,
)
from prompt2gerber.engines.placer.post_passes import (
    _snap_decoupling_caps as _snap_decoupling_caps_impl,
)
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas import BoardConstraints, PcbManifest

_DFM_002 = get_rule_thresholds(
    "dfm-002",
    {"default_courtyard_margin_mm": 0.25, "min_courtyard_gap_mm": 0.15},
)
_DFM_005 = get_rule_thresholds("dfm-005", {"bottom_passive_penalty": 5.0})
_POWER_001 = get_rule_thresholds(
    "power-001",
    {"max_trace_to_cap_mm": 3.0, "inner_pull_weight": 2.0},
)
_BGA_004 = get_rule_thresholds(
    "bga-004",
    {"escape_edge_min_pads": 32, "escape_edge_margin_mm": 1.2},
)


@dataclass(frozen=True)
class PlacementResult:
    """Optimized component placements and summary metrics."""

    placements: dict[str, dict[str, float | str]]
    hpwl_mm: float
    overlaps: int
    out_of_bounds: int
    cost: float = 0.0
    oob_free: int = 0
    oob_anchored: int = 0


from prompt2gerber.engines.placer.constraints_check import (  # noqa: F401
    _collect_obstacle_rects,
    _component_box_offsets,
    _component_half_extents,
    _component_layer,
    _hole_diameter_mm,
    _is_through_hole,
    _pair_overlap_area,
    _polygon_area,
    _segment_intersects_rect,
    _tht_pad_world_boxes,
    find_fixed_constraint_conflicts,
)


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
    # Give large unanchored ICs extra escape room from the board edge (`bga-004`).
    eff_clearance = clearance
    escape_min_pads = int(_BGA_004.get("escape_edge_min_pads", 32))
    escape_margin = float(_BGA_004.get("escape_edge_margin_mm", 1.2))
    if not comp.locked and len(comp.pads) >= escape_min_pads:
        eff_clearance = max(clearance, escape_margin)
    if use_poly and outline_poly is not None:
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        corner_penalty = 0.0
        for cx, cy in corners:
            if not point_in_polygon(cx, cy, outline_poly):
                corner_penalty += max(0.5, min_distance_to_polygon_edges(cx, cy, outline_poly))
            else:
                edge_dist = min_distance_to_polygon_edges(cx, cy, outline_poly)
                if edge_dist < eff_clearance:
                    corner_penalty += eff_clearance - edge_dist

        rx0, ry0, rx1, ry1 = (
            x0 - eff_clearance,
            y0 - eff_clearance,
            x1 + eff_clearance,
            y1 + eff_clearance,
        )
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
            return box, 1, corner_penalty + edge_crossings * max(1.0, eff_clearance * 2.0)
        return box, 0, 0.0
    if (
        x0 < eff_clearance
        or y0 < eff_clearance
        or x1 > w_mm - eff_clearance
        or y1 > h_mm - eff_clearance
    ):
        pen = (
            max(0.0, eff_clearance - x0)
            + max(0.0, eff_clearance - y0)
            + max(0.0, x1 - (w_mm - eff_clearance))
            + max(0.0, y1 - (h_mm - eff_clearance))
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
    tht_boxes: dict[str, list[tuple[float, float, float, float]]] = {
        ref: (
            _tht_pad_world_boxes(
                snapshot.components[ref],
                state[ref][0],
                state[ref][1],
                state[ref][2],
                layers[ref],
            )
            if tht[ref]
            else []
        )
        for ref in refs
    }
    for i in range(len(refs)):
        ri = refs[i]
        ba = boxes[ri]
        for j in range(i + 1, len(refs)):
            rj = refs[j]
            area = _pair_overlap_area(
                ba,
                boxes[rj],
                same_side=(layers[ri] == layers[rj]),
                tht_a=tht_boxes[ri],
                tht_b=tht_boxes[rj],
            )
            if area > 0.0:
                overlaps += 1
                overlap_area += area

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
                cap_limit = (
                    emc_targets.decoupling_limits.get(c_ref, max_cap_dist)
                    if emc_targets.decoupling_limits
                    else max_cap_dist
                )
                emc_penalty += _eval_decoupling_cost_val(min(dists), cap_limit, inner_pull_w)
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

        self.tht_boxes: list[list[tuple[float, float, float, float]]] = [
            (
                _tht_pad_world_boxes(
                    snapshot.components[ref],
                    state[ref][0],
                    state[ref][1],
                    state[ref][2],
                    layers[ref],
                )
                if self.tht[idx]
                else []
            )
            for idx, ref in enumerate(self.refs)
        ]

        for i in range(n):
            ba = self.boxes[i]
            ax0, ay0, ax1, ay1 = ba
            li = layers[self.refs[i]]
            tht_i = self.tht_boxes[i]
            for j in range(i + 1, n):
                area = _pair_overlap_area(
                    ba,
                    self.boxes[j],
                    same_side=(li == layers[self.refs[j]]),
                    tht_a=tht_i,
                    tht_b=self.tht_boxes[j],
                )
                if area > 0.0:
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
        cap_limit = (
            self.emc_targets.decoupling_limits.get(c_ref, self.max_cap_dist)
            if self.emc_targets.decoupling_limits
            else self.max_cap_dist
        )
        return _eval_decoupling_cost_val(best_d, cap_limit, self.inner_pull_w)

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
        new_tht_i = (
            _tht_pad_world_boxes(
                self.snapshot.components[self.refs[i]],
                pose[0],
                pose[1],
                pose[2],
                new_layer,
            )
            if self.tht[i]
            else []
        )
        new_pair_updates: list[tuple[int, int, float]] = []
        delta_ov_cnt = 0
        delta_ov_area = 0.0

        row_cnt = self.pair_ov_cnt[i]
        row_area = self.pair_ov_area[i]
        for j in range(len(self.refs)):
            if j == i:
                continue
            na = _pair_overlap_area(
                new_box,
                self.boxes[j],
                same_side=(new_layer == self.layers[self.refs[j]]),
                tht_a=new_tht_i,
                tht_b=self.tht_boxes[j],
            )
            nc = 1 if na > 0.0 else 0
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
        if self.tht[i]:
            self.tht_boxes[i] = _tht_pad_world_boxes(
                self.snapshot.components[ref],
                pose[0],
                pose[1],
                pose[2],
                new_layer,
            )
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
        comp_layer = _component_layer(comp, constraints)
        for r_deg in (0, 90, 180, 270):
            extents_cache[(ref, r_deg)] = _component_box_offsets(
                comp,
                float(r_deg),
                manifest,
                routing_margin_mm=comp_margin,
                layer=comp_layer,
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
        oob_free, oob_anchored = _count_oob_split(
            state, snapshot, constraints, manifest, routing_margin_mm, extents_cache
        )
        return PlacementResult(
            placements=_format_placements(state, snapshot, constraints, layers_override=layers_state),
            hpwl_mm=round(hpwl, 3),
            overlaps=overlaps,
            out_of_bounds=oob,
            oob_free=oob_free,
            oob_anchored=oob_anchored,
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
    movable_set = set(movable)
    macro_clusters = build_decoupling_clusters(emc_targets, movable_set, state)
    # Unlock clusters in the final 22% of annealing for local micro-adjustment (KB: `power-001`).
    cluster_unlock_frac = 0.78
    passive_swap_eligible = {
        r
        for r in movable
        if r.startswith(("R", "C", "FB", "RN")) and not _is_through_hole(snapshot.components[r])
    }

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
        is_layer_flip = False
        if ref in bottom_eligible and move_roll < 0.12:
            new_x, new_y, new_rot = old_x, old_y, old_rot
            new_layer = 2 if old_layer == 1 else 1
            is_layer_flip = True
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
        cluster_members = (
            macro_clusters.get(ref)
            if (not is_layer_flip and frac < cluster_unlock_frac)
            else None
        )
        if cluster_members:
            poses = compute_cluster_poses(
                ref,
                cluster_members,
                (cand_x, cand_y, new_rot),
                state,
                (clearance, max(clearance, w_mm - clearance), clearance, max(clearance, h_mm - clearance)),
            )
            saved_poses = [(m_ref, state[m_ref], layers_state[m_ref]) for m_ref, _, _, _ in poses]
            new_cost = cur_cost
            for m_ref, mx, my, mrot in poses:
                m_layer = new_layer if m_ref == ref else layers_state[m_ref]
                new_cost, m_tok = inc.evaluate_move(m_ref, mx, my, mrot, m_layer)
                inc.commit_move(m_tok)
            delta = new_cost - cur_cost
            if delta <= 0.0 or rng.random() < math.exp(-delta / max(1e-6, temp)):
                cur_cost = new_cost
                if cur_cost < best_cost:
                    best_cost = cur_cost
                    best_state = dict(state)
                    best_layers = dict(layers_state)
            else:
                for m_ref, (sx, sy, srot), sl in reversed(saved_poses):
                    _, rb_tok = inc.evaluate_move(m_ref, sx, sy, srot, sl)
                    inc.commit_move(rb_tok)
            continue

        new_cost, token = inc.evaluate_move(ref, cand_x, cand_y, new_rot, new_layer)
        delta = new_cost - cur_cost

        if delta <= 0.0 or rng.random() < math.exp(-delta / max(1e-6, temp)):
            inc.commit_move(token)
            cur_cost = new_cost
            if cur_cost < best_cost:
                best_cost = cur_cost
                best_state = dict(state)
                best_layers = dict(layers_state)

    # Local deterministic post-annealing pass: snap unanchored decoupling caps closer
    # to their target IC rail pad whenever a collision-free lower-cost pose exists (KB: `power-001`).
    _snap_decoupling_caps_impl(
        best_state,
        best_layers,
        movable_set=movable_set,
        snapshot=snapshot,
        constraints=constraints,
        manifest=manifest,
        routing_margin_mm=routing_margin_mm,
        extents_cache=extents_cache,
        emc_targets=emc_targets,
        evaluator_cls=_IncrementalEvaluator,
        bottom_eligible=bottom_eligible,
        passive_swap_eligible=passive_swap_eligible,
    )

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
    oob_free, oob_anchored = _count_oob_split(
        best_state, snapshot, constraints, manifest, routing_margin_mm, extents_cache
    )
    return PlacementResult(
        placements=_format_placements(
            best_state, snapshot, constraints, layers_override=best_layers
        ),
        hpwl_mm=round(final_hpwl, 3),
        overlaps=overlaps,
        out_of_bounds=oob,
        cost=round(final_cost, 3),
        oob_free=oob_free,
        oob_anchored=oob_anchored,
    )


def _count_oob_split(
    state: dict[str, tuple[float, float, float]],
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None,
    routing_margin_mm: float,
    extents_cache: dict[tuple[str, int], tuple[float, float, float, float]] | None,
) -> tuple[int, int]:
    """Split out-of-bounds components into `(oob_free, oob_anchored)` using `comp.locked`."""
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    clearance = constraints.board.edge_clearance_mm or 0.5
    outline_poly = constraints.board.outline_polygon_mm
    use_poly = bool(outline_poly and len(outline_poly) >= 3)
    oob_free = 0
    oob_anchored = 0
    for ref, (x, y, rot) in state.items():
        comp = snapshot.components[ref]
        _, is_oob, _ = _compute_box_and_oob(
            ref,
            x,
            y,
            rot,
            comp,
            manifest,
            routing_margin_mm,
            extents_cache,
            w_mm,
            h_mm,
            clearance,
            outline_poly,
            use_poly,
        )
        if is_oob:
            if comp.locked:
                oob_anchored += 1
            else:
                oob_free += 1
    return oob_free, oob_anchored


def _snap_decoupling_caps(
    state: dict[str, tuple[float, float, float]],
    layers: dict[str, int],
    *,
    movable_set: set[str],
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None,
    routing_margin_mm: float,
    extents_cache: dict[tuple[str, int], tuple[float, float, float, float]],
    emc_targets: _EmcTargets,
) -> int:
    """Delegate to `post_passes._snap_decoupling_caps` using `_IncrementalEvaluator`."""
    return _snap_decoupling_caps_impl(
        state,
        layers,
        movable_set=movable_set,
        snapshot=snapshot,
        constraints=constraints,
        manifest=manifest,
        routing_margin_mm=routing_margin_mm,
        extents_cache=extents_cache,
        emc_targets=emc_targets,
        evaluator_cls=_IncrementalEvaluator,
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
    return min(candidates, key=lambda r: (r.overlaps, r.oob_free, r.cost, r.hpwl_mm))
