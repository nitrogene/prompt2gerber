"""EMC physics calculations for PCB placement and post-routing metrology (ported from OBD2).

KB references: `power-001` & `power-003` (decoupling & via inductance), `power-004` (SMPS hot loop), `si-001` (return-path loop), `si-004` (field coupling/crosstalk), `if-002` (in-line ESD protection).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

# Vacuum permeability in H/m and converted to nH/mm
MU_0 = 4.0 * math.pi * 1e-7
MU_0_NH_PER_MM = MU_0 * 1e6


def polygon_area_shoelace(points: Sequence[tuple[float, float]]) -> float:
    """Compute the 2D polygon area in mm^2 using the Shoelace (Gauss) formula."""
    n = len(points)
    if n < 3:
        return 0.0

    area2 = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        area2 += x1 * y2 - x2 * y1
    return abs(area2) / 2.0


def loop_perimeter(points: Sequence[tuple[float, float]]) -> float:
    """Compute the total closed-loop perimeter in mm."""
    n = len(points)
    if n < 2:
        return 0.0

    perim = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        perim += math.hypot(x2 - x1, y2 - y1)
    return perim


def estimate_loop_inductance_nh(
    points: Sequence[tuple[float, float]],
    trace_width_mm: float = 0.3,
    reference_plane_height_mm: float = 0.2,
) -> float:
    """Estimate partial inductance of a closed loop in nH (microstrip or coplanar Grover model)."""
    if len(points) < 3:
        return 0.0

    area_mm2 = polygon_area_shoelace(points)
    perim_mm = loop_perimeter(points)
    if perim_mm <= 0.0:
        return 0.0

    w = max(0.1, trace_width_mm)
    h = reference_plane_height_mm

    if h > 0.0:
        ratio_hw = (5.98 * h) / (0.8 * w + 0.035)
        l_per_mm = (MU_0_NH_PER_MM / (2.0 * math.pi)) * max(0.3, math.log(max(1.1, ratio_hw)))
        trace_inductance = l_per_mm * (perim_mm / 2.0)
        aperture_inductance = (MU_0_NH_PER_MM * area_mm2) / (perim_mm + 4.0 * h)
        l_nh = trace_inductance + aperture_inductance
    else:
        r0 = max(0.05, 0.25 * w)
        ratio = max(1e-4, area_mm2 / (perim_mm**2))
        geometry_factor = min(1.0, 4.0 * math.pi * ratio)
        base_l = (
            (MU_0_NH_PER_MM / math.pi)
            * perim_mm
            * max(0.5, math.log(max(2.0, 2.0 * perim_mm / r0)) - 1.5)
        )
        l_nh = base_l * math.sqrt(geometry_factor)

    return round(max(0.1, l_nh), 3)


def magnetic_field_coupling(
    dist_mm: float,
    orientation_deg_1: float = 0.0,
    orientation_deg_2: float = 0.0,
    min_dist_mm: float = 1.0,
) -> float:
    """Compute dipolar magnetic field coupling (1/r^3 decay with angular orthogonality)."""
    effective_dist = max(0.5, dist_mm)
    spatial_factor = (min_dist_mm / effective_dist) ** 3
    angle_diff_rad = math.radians(orientation_deg_1 - orientation_deg_2)
    angular_factor = 0.2 + 0.8 * abs(math.cos(angle_diff_rad))
    return spatial_factor * angular_factor


def electric_field_coupling(dist_mm: float, min_dist_mm: float = 1.0) -> float:
    """Compute capacitive electric field coupling (1/r^2 decay)."""
    effective_dist = max(0.5, dist_mm)
    return (min_dist_mm / effective_dist) ** 2


def decoupling_effective_inductance_nh(
    dist_mm: float,
    via_count: int = 2,
    via_inductance_nh: float = 0.8,
    trace_inductance_nh_per_mm: float = 0.8,
) -> float:
    """Estimate parasitic connection inductance of a decoupling capacitor in nH."""
    l_trace = trace_inductance_nh_per_mm * max(0.0, dist_mm)
    l_vias = (via_inductance_nh / max(1, via_count)) * 2.0
    return round(l_trace + l_vias, 3)


def in_line_path_metrics(
    source_pt: tuple[float, float],
    protection_pt: tuple[float, float],
    target_pt: tuple[float, float],
) -> tuple[bool, float, float]:
    """Evaluate Source -> Protection -> Target in-line EMC routing topology."""
    d_sp = math.hypot(protection_pt[0] - source_pt[0], protection_pt[1] - source_pt[1])
    d_pt = math.hypot(target_pt[0] - protection_pt[0], target_pt[1] - protection_pt[1])
    d_st = math.hypot(target_pt[0] - source_pt[0], target_pt[1] - source_pt[1])

    detour_mm = max(0.0, (d_sp + d_pt) - d_st)
    order_violation_mm = max(0.0, d_sp - d_st)
    is_ordered = d_sp <= d_st + 0.5
    return is_ordered, round(detour_mm, 3), round(order_violation_mm, 3)
