"""Collision-free simulated annealing PCB placer (inspired by OBD2 pcb-placer).

KB references: `dfm-001` (edge clearance), `dfm-002` (courtyard margin), `dfm-004` (mounting holes/keepouts), `dfm-005` (single- vs. double-sided reflow), `power-001` (per-IC decoupling), `if-002` (in-line ESD), `if-006` (RF keepouts), `if-007` (discrete RF inline chain).
"""

from __future__ import annotations

import math
import os
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from prompt2gerber.engines.placer.emc_targets import (  # noqa: F401
    _EmcTargets,
    _eval_bus_crossing_cost,
    _eval_domain_pair_cost,
    _eval_rigid_group_cost,
    _extract_emc_targets,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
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


from prompt2gerber.engines.placer.evaluator import (
    _compute_box_and_oob,
    _evaluate,
    _IncrementalEvaluator,
)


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
