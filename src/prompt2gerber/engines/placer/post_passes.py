"""Deterministic post-annealing local refinement passes for PCB placement.

KB references: `power-001` (per-IC decoupling proximity).
"""

from __future__ import annotations

import math
from typing import Any

from prompt2gerber.engines.placer.emc_targets import (
    _decoupling_pad_distance_mm,
    _EmcTargets,
)
from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas import BoardConstraints, PcbManifest

_POWER_001 = get_rule_thresholds(
    "power-001",
    {"max_trace_to_cap_mm": 3.0, "inner_pull_weight": 2.0},
)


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
    evaluator_cls: type[Any],
) -> int:
    """Greedily move unanchored decoupling caps closer to their target IC rail pad."""
    if not emc_targets.decoupling_groups or not movable_set:
        return 0

    max_cap_dist = float(_POWER_001.get("max_trace_to_cap_mm", 3.0))
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    edge_cl = float(
        constraints.board.edge_clearance_mm
        if constraints.board.edge_clearance_mm is not None
        else 0.5
    )
    min_x, max_x = edge_cl, max(edge_cl, w_mm - edge_cl)
    min_y, max_y = edge_cl, max(edge_cl, h_mm - edge_cl)

    snap_inc = evaluator_cls(
        state=state,
        snapshot=snapshot,
        constraints=constraints,
        manifest=manifest,
        routing_margin_mm=routing_margin_mm,
        extents_cache=extents_cache,
        layers=layers,
        emc_targets=emc_targets,
    )
    cur_cost = snap_inc.cur_cost
    moved = 0
    angles = (0.0, 0.78539816, 1.5707963, 2.3561945, 3.1415927, 3.9269908, 4.7123890, 5.4977871)
    radii = (1.4, 2.0, 2.6, 3.2, 4.0)

    for c_ref, target_ics in emc_targets.decoupling_groups:
        if c_ref not in movable_set or c_ref not in state:
            continue
        valid_ics = [u for u in target_ics if u in state]
        if not valid_ics:
            continue
        cur_d = min(
            _decoupling_pad_distance_mm(
                c_ref,
                u_ref,
                state,
                emc_targets.pad_offsets,
                emc_targets.decoupling_pads,
            )
            for u_ref in valid_ics
        )
        cap_limit_mm = (
            emc_targets.decoupling_limits.get(c_ref, max_cap_dist)
            if emc_targets.decoupling_limits
            else max_cap_dist
        )
        if cur_d <= cap_limit_mm:
            continue

        # Build anchor points around the nearest target IC rail pad(s).
        anchors: list[tuple[float, float]] = []
        for u_ref in valid_ics:
            ux, uy, urot = state[u_ref]
            u_rot_key = round(urot) % 360
            pair_pads = emc_targets.decoupling_pads.get((c_ref, u_ref))
            if pair_pads and pair_pads[1]:
                for up in pair_pads[1][:4]:
                    udx, udy = emc_targets.pad_offsets.get((u_ref, up, u_rot_key), (0.0, 0.0))
                    anchors.append((ux + udx, uy + udy))
            else:
                anchors.append((ux, uy))

        cur_layer = layers[c_ref]
        best_token: Any = None
        best_cand_cost = cur_cost
        best_cand_d = cur_d

        for ax, ay in anchors:
            for r in radii:
                for ang in angles:
                    cx = round(max(min_x, min(max_x, ax + r * math.cos(ang))), 2)
                    cy = round(max(min_y, min(max_y, ay + r * math.sin(ang))), 2)
                    for rot in (0.0, 90.0, 180.0, 270.0):
                        cand_cost, token = snap_inc.evaluate_move(c_ref, cx, cy, rot, cur_layer)
                        if cand_cost >= best_cand_cost - 1e-6:
                            continue
                        if token[10] > 0:
                            continue
                        cand_d = min(
                            _decoupling_pad_distance_mm(
                                c_ref,
                                u_ref,
                                state,
                                emc_targets.pad_offsets,
                                emc_targets.decoupling_pads,
                                override_ref=c_ref,
                                override_pose=(cx, cy, rot),
                            )
                            for u_ref in valid_ics
                        )
                        if cand_d < best_cand_d - 0.15:
                            best_cand_d = cand_d
                            best_cand_cost = cand_cost
                            best_token = token
            if best_cand_d <= max_cap_dist:
                break

        if best_token is not None:
            snap_inc.commit_move(best_token)
            cur_cost = best_cand_cost
            moved += 1

    return moved

