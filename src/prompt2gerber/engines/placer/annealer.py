"""Collision-free simulated annealing PCB placer (inspired by OBD2 pcb-placer)."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot, ComponentGeometry
from prompt2gerber.schemas import BoardConstraints, PcbManifest


@dataclass(frozen=True)
class PlacementResult:
    """Optimized component placements and summary metrics."""

    placements: dict[str, dict[str, float]]
    hpwl_mm: float
    overlaps: int
    out_of_bounds: int


def _component_half_extents(
    comp: ComponentGeometry,
    rot_deg: float,
    manifest: PcbManifest | None = None,
) -> tuple[float, float]:
    """Compute half-width and half-height (mm) including courtyard margin."""
    if manifest and comp.designator in manifest.components:
        pkg_name = manifest.components[comp.designator].package
        if pkg_name in manifest.packages:
            pkg = manifest.packages[pkg_name]
            margin = pkg.courtyard_margin_mm or 0.25
            w = pkg.width_mm + 2 * margin
            h = pkg.length_mm + 2 * margin
            if round(rot_deg) % 180 == 90:
                return h / 2.0, w / 2.0
            return w / 2.0, h / 2.0

    if not comp.pads:
        return 1.5, 1.5

    xs = [p.dx_0_mm for p in comp.pads]
    ys = [p.dy_0_mm for p in comp.pads]
    max_pad_w = max((p.width_mm for p in comp.pads), default=0.6)
    max_pad_h = max((p.height_mm for p in comp.pads), default=0.6)
    w = (max(xs) - min(xs)) + max_pad_w + 0.8
    h = (max(ys) - min(ys)) + max_pad_h + 0.8
    if round(rot_deg) % 180 == 90:
        return h / 2.0, w / 2.0
    return w / 2.0, h / 2.0


def _evaluate(
    state: dict[str, tuple[float, float, float]],
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None,
) -> tuple[float, float, int, int]:
    """Evaluate `(cost, hpwl_mm, overlaps, out_of_bounds)` for a placement state."""
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    clearance = constraints.board.edge_clearance_mm or 0.5

    boxes: dict[str, tuple[float, float, float, float]] = {}
    out_of_bounds = 0
    oob_penalty = 0.0

    for ref, (x, y, rot) in state.items():
        hx, hy = _component_half_extents(snapshot.components[ref], rot, manifest)
        x0, y0, x1, y1 = x - hx, y - hy, x + hx, y + hy
        boxes[ref] = (x0, y0, x1, y1)
        if x0 < clearance or y0 < clearance or x1 > w_mm - clearance or y1 > h_mm - clearance:
            out_of_bounds += 1
            oob_penalty += (
                max(0.0, clearance - x0)
                + max(0.0, clearance - y0)
                + max(0.0, x1 - (w_mm - clearance))
                + max(0.0, y1 - (h_mm - clearance))
            )

    overlaps = 0
    overlap_area = 0.0
    refs = list(boxes.keys())
    for i in range(len(refs)):
        ax0, ay0, ax1, ay1 = boxes[refs[i]]
        for j in range(i + 1, len(refs)):
            bx0, by0, bx1, by1 = boxes[refs[j]]
            dx = min(ax1, bx1) - max(ax0, bx0)
            dy = min(ay1, by1) - max(ay0, by0)
            if dx > 0.0 and dy > 0.0:
                overlaps += 1
                overlap_area += dx * dy

    # Half-Perimeter Wire Length (HPWL) over all signal nets (exclude plane nets)
    plane_nets = set(constraints.plane_nets)
    hpwl = 0.0
    for net_name, conns in snapshot.nets.items():
        if net_name in plane_nets or len(conns) < 2:
            continue
        xs = [state[ref][0] for ref, _ in conns if ref in state]
        ys = [state[ref][1] for ref, _ in conns if ref in state]
        if len(xs) >= 2:
            hpwl += (max(xs) - min(xs)) + (max(ys) - min(ys))

    cost = hpwl + 500.0 * overlap_area + 250.0 * oob_penalty
    return cost, hpwl, overlaps, out_of_bounds


def place_board(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    manifest: PcbManifest | None = None,
    iterations: int = 1500,
    seed: int = 42,
) -> PlacementResult:
    """Optimize non-locked component coordinates using simulated annealing."""
    rng = random.Random(seed)
    w_mm = constraints.board.width_mm
    h_mm = constraints.board.height_mm
    clearance = constraints.board.edge_clearance_mm or 0.5

    state: dict[str, tuple[float, float, float]] = {}
    movable: list[str] = []

    for ref, comp in snapshot.components.items():
        if ref in constraints.anchors:
            anchor = constraints.anchors[ref]
            state[ref] = (anchor.x_mm, anchor.y_mm, anchor.rot_deg)
        elif comp.locked:
            state[ref] = (comp.x_mm, comp.y_mm, comp.rotation)
        else:
            x0 = max(clearance + 2.0, min(w_mm - clearance - 2.0, comp.x_mm))
            y0 = max(clearance + 2.0, min(h_mm - clearance - 2.0, comp.y_mm))
            state[ref] = (x0, y0, comp.rotation)
            movable.append(ref)

    if not movable:
        _, hpwl, overlaps, oob = _evaluate(state, snapshot, constraints, manifest)
        return PlacementResult(
            placements={
                r: {"x_mm": round(v[0], 3), "y_mm": round(v[1], 3), "rot_deg": v[2]}
                for r, v in state.items()
            },
            hpwl_mm=round(hpwl, 3),
            overlaps=overlaps,
            out_of_bounds=oob,
        )

    cur_cost, _, _, _ = _evaluate(state, snapshot, constraints, manifest)
    best_state = dict(state)
    best_cost = cur_cost

    t_start = 20.0
    t_end = 0.05
    for step in range(iterations):
        frac = step / max(1, iterations - 1)
        temp = t_start * ((t_end / t_start) ** frac)

        ref = rng.choice(movable)
        old_x, old_y, old_rot = state[ref]
        hx, hy = _component_half_extents(snapshot.components[ref], old_rot, manifest)

        if rng.random() < 0.2:
            new_rot = rng.choice([0.0, 90.0, 180.0, 270.0])
            new_x, new_y = old_x, old_y
        else:
            step_mm = max(0.5, 6.0 * (1.0 - frac))
            new_x = max(
                clearance + hx,
                min(w_mm - clearance - hx, old_x + rng.uniform(-step_mm, step_mm)),
            )
            new_y = max(
                clearance + hy,
                min(h_mm - clearance - hy, old_y + rng.uniform(-step_mm, step_mm)),
            )
            new_rot = old_rot

        state[ref] = (round(new_x, 2), round(new_y, 2), new_rot)
        new_cost, _, _, _ = _evaluate(state, snapshot, constraints, manifest)
        delta = new_cost - cur_cost

        if delta <= 0.0 or rng.random() < math.exp(-delta / max(1e-6, temp)):
            cur_cost = new_cost
            if cur_cost < best_cost:
                best_cost = cur_cost
                best_state = dict(state)
        else:
            state[ref] = (old_x, old_y, old_rot)

    _, final_hpwl, overlaps, oob = _evaluate(best_state, snapshot, constraints, manifest)
    return PlacementResult(
        placements={
            r: {"x_mm": round(v[0], 3), "y_mm": round(v[1], 3), "rot_deg": v[2]}
            for r, v in best_state.items()
        },
        hpwl_mm=round(final_hpwl, 3),
        overlaps=overlaps,
        out_of_bounds=oob,
    )
