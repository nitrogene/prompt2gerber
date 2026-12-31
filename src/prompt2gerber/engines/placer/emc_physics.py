"""EMC physics calculations for PCB placement and post-routing metrology (ported from OBD2).

KB references: `power-001` & `power-003` (decoupling & via inductance), `power-004` (SMPS hot loop), `si-001` (return-path loop), `si-004` (field coupling/crosstalk), `if-002` (in-line ESD protection).
"""

from __future__ import annotations

import heapq
import math
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from prompt2gerber.kb import get_rule_thresholds

if TYPE_CHECKING:
    from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
    from prompt2gerber.schemas import BoardConstraints

_POWER_001 = get_rule_thresholds(
    "power-001",
    {"max_trace_to_cap_mm": 3.0, "max_bulk_cap_dist_mm": 10.0},
)

_POWER_003 = get_rule_thresholds(
    "power-003",
    {"via_inductance_nh": 0.8, "trace_inductance_nh_per_mm": 0.8},
)
_POWER_006 = get_rule_thresholds(
    "power-006",
    {
        "ipc2221_k_ext": 0.048,
        "ipc2221_k_int": 0.024,
        "ipc2221_b": 0.44,
        "ipc2221_c": 0.725,
        "default_temp_rise_c": 10.0,
        "default_copper_oz": 1.0,
    },
)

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
    via_inductance_nh: float | None = None,
    trace_inductance_nh_per_mm: float | None = None,
) -> float:
    """Estimate parasitic connection inductance of a decoupling capacitor in nH."""
    v_nh = (
        float(_POWER_003.get("via_inductance_nh", 0.8))
        if via_inductance_nh is None
        else via_inductance_nh
    )
    t_nh = (
        float(_POWER_003.get("trace_inductance_nh_per_mm", 0.8))
        if trace_inductance_nh_per_mm is None
        else trace_inductance_nh_per_mm
    )
    l_trace = t_nh * max(0.0, dist_mm)
    l_vias = (v_nh / max(1, via_count)) * 2.0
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


def compute_ipc2221_min_width_mm(
    current_a: float,
    temp_rise_c: float | None = None,
    copper_oz: float | None = None,
    internal: bool = False,
) -> float:
    """Compute minimum PCB trace width (mm) per IPC-2221B §6.2 (`power-006`)."""
    if current_a <= 0.0:
        return 0.0
    k = float(
        _POWER_006.get("ipc2221_k_int", 0.024)
        if internal
        else _POWER_006.get("ipc2221_k_ext", 0.048)
    )
    b = float(_POWER_006.get("ipc2221_b", 0.44))
    c = float(_POWER_006.get("ipc2221_c", 0.725))
    dt = (
        float(_POWER_006.get("default_temp_rise_c", 10.0))
        if temp_rise_c is None
        else max(1.0, temp_rise_c)
    )
    oz = (
        float(_POWER_006.get("default_copper_oz", 1.0))
        if copper_oz is None
        else max(0.5, copper_oz)
    )
    area_mils2 = (current_a / (k * (dt**b))) ** (1.0 / c)
    width_mils = area_mils2 / (oz * 1.378)
    return round(width_mils * 0.0254, 3)


def _routed_path_length_mm(
    tracks: Sequence[tuple[float, float, float, float, float, str]],
    net_name: str,
    start_pt: tuple[float, float],
    end_pt: tuple[float, float],
) -> tuple[float, float] | None:
    """Return `(shortest_routed_mm, avg_width_mm)` along `net_name` segments, or `None`."""
    net_segs = [t for t in tracks if t[5] == net_name]
    if not net_segs:
        return None

    def _snap(pt: tuple[float, float]) -> tuple[float, float]:
        return (round(pt[0], 3), round(pt[1], 3))

    adj: dict[tuple[float, float], list[tuple[tuple[float, float], float]]] = {}
    widths: list[float] = []
    nodes: list[tuple[float, float]] = []
    for x1, y1, x2, y2, w, _ in net_segs:
        p1, p2 = _snap((x1, y1)), _snap((x2, y2))
        seg_len = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        adj.setdefault(p1, []).append((p2, seg_len))
        adj.setdefault(p2, []).append((p1, seg_len))
        widths.append(w)
        nodes.append(p1)
        nodes.append(p2)

    if not nodes:
        return None
    s_node = min(nodes, key=lambda n: math.hypot(n[0] - start_pt[0], n[1] - start_pt[1]))
    e_node = min(nodes, key=lambda n: math.hypot(n[0] - end_pt[0], n[1] - end_pt[1]))
    if (
        math.hypot(s_node[0] - start_pt[0], s_node[1] - start_pt[1]) > 5.0
        or math.hypot(e_node[0] - end_pt[0], e_node[1] - end_pt[1]) > 5.0
    ):
        return None

    dist_map: dict[tuple[float, float], float] = {s_node: 0.0}
    pq: list[tuple[float, tuple[float, float]]] = [(0.0, s_node)]
    while pq:
        d, u = heapq.heappop(pq)
        if u == e_node:
            avg_w = sum(widths) / len(widths) if widths else 0.3
            return round(d, 2), round(avg_w, 3)
        if d > dist_map.get(u, float("inf")):
            continue
        for v, w_len in adj.get(u, []):
            nd = d + w_len
            if nd < dist_map.get(v, float("inf")):
                dist_map[v] = nd
                heapq.heappush(pq, (nd, v))
    return None


_NON_DEC_CAP_RE = re.compile(
    r"(RST|RESET|_EN\b|_EN_|_SS\b|_SS_|SOFT|COMP|BOOT|XTAL|OSC|^C_X\d|^C_Y\d|FILT|DELAY|^C_CT)",
    re.IGNORECASE,
)
_NON_IC_TARGET_RE = re.compile(
    r"(^(?:D|Q|J|SW|K|TP|Y)(?:\d|_|$)|ESD|TVS)",
    re.IGNORECASE,
)
_BULK_FP_TOKENS = ("CP_", "ELEC", "TANTALUM", "1210", "2220", "2917", "D6.3", "D8.", "D10.")
_CAP_UF_RE = re.compile(r"(?<![0-9.])(\d+(?:\.\d+)?)\s*[uµ]F(?![A-Za-z])", re.IGNORECASE)


def is_bulk_capacitor(ref: str, footprint: str, value: str = "") -> bool:
    """Return True for bulk reservoir capacitors (>= 10 uF, BULK ref, or large elec/tantalum)."""
    if "BULK" in ref.upper():
        return True
    fp_up = footprint.upper()
    if any(tok in fp_up for tok in _BULK_FP_TOKENS):
        return True
    for text in (value, ref):
        m = _CAP_UF_RE.search(text)
        if m and float(m.group(1)) >= 10.0:
            return True
    return False


def is_non_decoupling_cap_ref(ref: str) -> bool:
    """Return True for RC/reset/enable/soft-start/compensation/oscillator capacitors."""
    return bool(_NON_DEC_CAP_RE.search(ref))


def is_decoupling_ic_candidate(ref: str, footprint: str, pad_count: int) -> bool:
    """Return True if a component is a plausible IC target for decoupling capacitors."""
    if pad_count < 4:
        return False
    tag = f"{ref} {footprint}".upper()
    if _NON_IC_TARGET_RE.search(ref):
        return False
    return not any(tok in tag for tok in ("ESD", "TVS"))


def compute_post_routing_emc_metrics(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    component_near: Mapping[str, list[str]] | None = None,
    component_values: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Compute post-routing EMC metrology (decoupling ESL, ESD in-line, SMPS loops)."""
    comp_nets: dict[str, set[str]] = {}
    for net_name, conns in snapshot.nets.items():
        for ref, _ in conns:
            comp_nets.setdefault(ref, set()).add(net_name)

    plane_set = {n.upper() for n in constraints.plane_nets} or {"GND"}
    max_cap_dist = float(_POWER_001.get("max_trace_to_cap_mm", 3.0))
    max_bulk_dist = float(_POWER_001.get("max_bulk_cap_dist_mm", 10.0))
    ic_refs = [
        ref
        for ref, comp in snapshot.components.items()
        if is_decoupling_ic_candidate(ref, comp.footprint, len(comp.pads))
    ]

    # 1. Decoupling capacitor effective inductance (routed polyline if present, else Euclidean)
    max_decoupling_nh = 0.0
    max_decoupling_dist_mm = 0.0
    worst_pair: str | None = None
    decoupling_count = 0
    routed_measurements = 0
    over_limit: list[dict[str, Any]] = []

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
        raw_near = [
            t
            for t in (component_near or {}).get(ref, [])
            if t != ref and t in snapshot.components
        ]
        explicit_ic_near = [t for t in raw_near if t in ic_refs]
        # Honor explicit `near` targets (including inductors like `L1` on buck output caps)
        # before falling back to unrelated ICs sharing the same rail (KB: `power-001`).
        target_ics = explicit_ic_near or raw_near or [
            ic for ic in ic_refs if ic != ref and rail in comp_nets.get(ic, set())
        ]
        if not target_ics:
            continue
        nearest_ic = min(
            target_ics,
            key=lambda ic: math.hypot(
                comp.x_mm - snapshot.components[ic].x_mm,
                comp.y_mm - snapshot.components[ic].y_mm,
            ),
        )
        u_comp = snapshot.components[nearest_ic]
        c_pads = [p for p in comp.pads if p.net == rail]
        u_pads = [p for p in u_comp.pads if p.net == rail]
        c_pt = (c_pads[0].x_mm, c_pads[0].y_mm) if c_pads else (comp.x_mm, comp.y_mm)
        u_pt = (
            min(
                ((p.x_mm, p.y_mm) for p in u_pads),
                key=lambda pt: math.hypot(pt[0] - c_pt[0], pt[1] - c_pt[1]),
            )
            if u_pads
            else (u_comp.x_mm, u_comp.y_mm)
        )
        euclid_mm = round(math.hypot(c_pt[0] - u_pt[0], c_pt[1] - u_pt[1]), 2)

        routed = _routed_path_length_mm(snapshot.routed_tracks, rail, c_pt, u_pt)
        if routed is not None:
            dist_mm, _ = routed
            routed_measurements += 1
        else:
            dist_mm = euclid_mm

        nearby_vias = sum(
            1
            for vx, vy, _vd, vnet in snapshot.routed_vias
            if vnet in (rail, *constraints.plane_nets)
            and math.hypot(vx - comp.x_mm, vy - comp.y_mm) <= 3.0
        )
        l_nh = decoupling_effective_inductance_nh(dist_mm, via_count=max(2, nearby_vias))
        decoupling_count += 1
        pair_name = f"{ref}->{nearest_ic}"
        if l_nh > max_decoupling_nh:
            max_decoupling_nh = l_nh
            max_decoupling_dist_mm = dist_mm
            worst_pair = pair_name
        comp_val = (component_values or {}).get(ref, comp.primitive_id)
        is_bulk = is_bulk_capacitor(ref, comp.footprint, comp_val)
        cap_limit_mm = max_bulk_dist if is_bulk else max_cap_dist
        if dist_mm > cap_limit_mm:
            detour_ratio = round(dist_mm / euclid_mm, 2) if euclid_mm > 0.05 else 1.0
            over_limit.append(
                {
                    "pair": pair_name,
                    "cap_type": "bulk" if is_bulk else "hf",
                    "limit_mm": cap_limit_mm,
                    "dist_mm": dist_mm,
                    "euclid_dist_mm": euclid_mm,
                    "detour_ratio": detour_ratio,
                    "inductance_nh": l_nh,
                }
            )

    # 2. In-line ESD / TVS protection topology
    esd_inline: list[dict[str, Any]] = []
    conn_refs = [ref for ref in snapshot.components if ref.upper().startswith("J")]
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
                and not any(tok in f"{u} {snapshot.components[u].footprint}".upper() for tok in ("ESD", "TVS"))
                and net_name in comp_nets.get(u, set())
            ]
            if not j_matches or not u_matches:
                continue
            j_comp = snapshot.components[j_matches[0]]
            u_comp = snapshot.components[u_matches[0]]
            ordered, detour, violation = in_line_path_metrics(
                (j_comp.x_mm, j_comp.y_mm),
                (comp.x_mm, comp.y_mm),
                (u_comp.x_mm, u_comp.y_mm),
            )
            esd_inline.append(
                {
                    "esd": ref,
                    "connector": j_matches[0],
                    "ic": u_matches[0],
                    "net": net_name,
                    "is_ordered": ordered,
                    "detour_mm": detour,
                    "order_violation_mm": violation,
                }
            )

    # 3. Switching / power inductor loop inductance estimate
    smps_loops: list[dict[str, Any]] = []
    for l_ref, l_comp in sorted(snapshot.components.items()):
        if not l_ref.upper().startswith("L"):
            continue
        l_rails = [
            n for n in comp_nets.get(l_ref, set()) if n.upper() not in plane_set and n.upper() != "GND"
        ]
        if not l_rails:
            continue
        for u_ref in ic_refs:
            if not any(r in comp_nets.get(u_ref, set()) for r in l_rails):
                continue
            u_comp = snapshot.components[u_ref]
            caps = [
                c_ref
                for c_ref, c_comp in sorted(snapshot.components.items())
                if c_ref.upper().startswith("C")
                and len(c_comp.pads) == 2
                and any(r in comp_nets.get(c_ref, set()) for r in l_rails)
            ]
            if not caps:
                continue
            c_comp = snapshot.components[caps[0]]
            rail_widths = [t[4] for t in snapshot.routed_tracks if t[5] in l_rails]
            avg_trace_w = (sum(rail_widths) / len(rail_widths)) if rail_widths else 0.3
            l_nh = estimate_loop_inductance_nh(
                [(c_comp.x_mm, c_comp.y_mm), (u_comp.x_mm, u_comp.y_mm), (l_comp.x_mm, l_comp.y_mm)],
                trace_width_mm=avg_trace_w,
            )
            smps_loops.append(
                {
                    "ic": u_ref,
                    "inductor": l_ref,
                    "cap": caps[0],
                    "trace_width_mm": round(avg_trace_w, 3),
                    "loop_inductance_nh": l_nh,
                }
            )
            break

    return {
        "measurement_mode": "routed_polyline" if routed_measurements > 0 else "euclidean_fallback",
        "decoupling_pairs_count": decoupling_count,
        "max_decoupling_nh": max_decoupling_nh,
        "max_decoupling_dist_mm": max_decoupling_dist_mm,
        "worst_decoupling_pair": worst_pair,
        "decoupling_over_limit": over_limit,
        "esd_inline": esd_inline,
        "smps_loops": smps_loops,
    }
