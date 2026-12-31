"""Hybrid macro-component clustering helpers for PCB placement annealing.

Groups each IC with its exclusive unanchored decoupling capacitors so they
translate and rotate together during the main annealing phase, then unlock
for local polish and deterministic post-pass snapping.

KB references: `power-001` (per-IC decoupling proximity).
"""

from __future__ import annotations

import math

from prompt2gerber.engines.placer.emc_targets import _EmcTargets
from prompt2gerber.engines.placer.geometry import rotate_vector


def build_decoupling_clusters(
    emc_targets: _EmcTargets,
    movable_set: set[str],
    state: dict[str, tuple[float, float, float]],
    *,
    max_cluster_caps_per_ic: int = 12,
) -> dict[str, tuple[str, ...]]:
    """Build deterministic ``ic_ref -> (cap_refs...)`` clusters for exclusive caps.

    A decoupling capacitor is attached to an IC only when it is unanchored
    (``c_ref in movable_set``), present in ``state``, and targets a single valid
    IC so shared bulk capacitors on multi-IC rails remain free to balance.
    """
    if not emc_targets.decoupling_groups or not movable_set:
        return {}

    raw: dict[str, list[str]] = {}
    assigned_caps: set[str] = set()

    for c_ref, target_ics in emc_targets.decoupling_groups:
        if c_ref in assigned_caps or c_ref not in movable_set or c_ref not in state:
            continue
        valid_ics = [u for u in target_ics if u in state and u != c_ref]
        if len(valid_ics) != 1:
            continue
        u_ref = valid_ics[0]
        bucket = raw.setdefault(u_ref, [])
        if len(bucket) >= max_cluster_caps_per_ic:
            continue
        bucket.append(c_ref)
        assigned_caps.add(c_ref)

    return {u_ref: tuple(caps) for u_ref, caps in raw.items() if caps}


def compute_cluster_poses(
    ic_ref: str,
    member_refs: tuple[str, ...],
    new_ic_pose: tuple[float, float, float],
    state: dict[str, tuple[float, float, float]],
    bounds: tuple[float, float, float, float],
) -> list[tuple[str, float, float, float]]:
    """Compute rigid cluster member poses after translating/rotating ``ic_ref``.

    ``bounds`` is ``(min_x, max_x, min_y, max_y)`` used to keep members inside
    the board outline. Returns ``[(ref, x, y, rot), ...]`` starting with ``ic_ref``.
    """
    old_x, old_y, old_rot = state[ic_ref]
    new_x, new_y, new_rot = new_ic_pose
    drot = (new_rot - old_rot) % 360.0
    min_x, max_x, min_y, max_y = bounds

    poses: list[tuple[str, float, float, float]] = [(ic_ref, new_x, new_y, new_rot)]
    for m_ref in member_refs:
        if m_ref not in state:
            continue
        mx, my, mrot = state[m_ref]
        rx, ry = rotate_vector(mx - old_x, my - old_y, drot)
        cx = round(max(min_x, min(max_x, new_x + rx)), 2)
        cy = round(max(min_y, min(max_y, new_y + ry)), 2)
        crot = (mrot + drot) % 360.0
        if not math.isfinite(cx) or not math.isfinite(cy):
            continue
        poses.append((m_ref, cx, cy, crot))
    return poses
