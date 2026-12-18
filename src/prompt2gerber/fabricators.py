"""Manufacturer design-rule profiles (JLCPCB, PCBWay, OSHPark).

KB references: `rules-002` (fabricator profiles), `stackup-003` (4L stackup heights).
"""

from __future__ import annotations

from dataclasses import dataclass

from prompt2gerber.kb import get_rule_thresholds
from prompt2gerber.schemas.constraints import BoardConstraints


@dataclass(frozen=True)
class FabricatorProfile:
    """Minimum manufacturing capabilities and default design rules for a PCB fab."""

    name: str
    display_name: str
    min_track_width_mm: float
    min_clearance_mm: float
    min_via_drill_mm: float
    min_via_diameter_mm: float
    min_annular_ring_mm: float
    min_edge_clearance_mm: float
    default_track_width_mm: float = 0.25
    default_clearance_mm: float = 0.20
    default_edge_clearance_mm: float = 0.50
    stackup_heights_4l_mm: tuple[float, ...] = (0.0, 0.21, 1.39, 1.60)


FABRICATOR_PROFILES: dict[str, FabricatorProfile] = {
    "jlcpcb": FabricatorProfile(
        name="jlcpcb",
        display_name="JLCPCB",
        min_track_width_mm=0.127,
        min_clearance_mm=0.127,
        min_via_drill_mm=0.30,
        min_via_diameter_mm=0.45,
        min_annular_ring_mm=0.075,
        min_edge_clearance_mm=0.30,
    ),
    "jlcpcb-hdi": FabricatorProfile(
        name="jlcpcb-hdi",
        display_name="JLCPCB 6L+ HDI",
        min_track_width_mm=0.09,
        min_clearance_mm=0.09,
        min_via_drill_mm=0.15,
        min_via_diameter_mm=0.25,
        min_annular_ring_mm=0.05,
        min_edge_clearance_mm=0.30,
        default_track_width_mm=0.15,
        default_clearance_mm=0.15,
    ),
    "pcbway": FabricatorProfile(
        name="pcbway",
        display_name="PCBWay",
        min_track_width_mm=0.15,
        min_clearance_mm=0.15,
        min_via_drill_mm=0.30,
        min_via_diameter_mm=0.50,
        min_annular_ring_mm=0.10,
        min_edge_clearance_mm=0.30,
    ),
    "oshpark": FabricatorProfile(
        name="oshpark",
        display_name="OSHPark",
        min_track_width_mm=0.152,
        min_clearance_mm=0.152,
        min_via_drill_mm=0.254,
        min_via_diameter_mm=0.508,
        min_annular_ring_mm=0.127,
        min_edge_clearance_mm=0.381,
    ),
}


def get_fabricator_profile(name: str) -> FabricatorProfile:
    """Return the `FabricatorProfile` for `name` (case-insensitive) or raise `ValueError`."""
    key = name.lower().strip()
    if key not in FABRICATOR_PROFILES:
        supported = ", ".join(sorted(FABRICATOR_PROFILES))
        raise ValueError(f"Unknown fabricator '{name}'. Supported fabricators: {supported}")
    return FABRICATOR_PROFILES[key]


def apply_fabricator_profile(
    constraints: BoardConstraints,
    fab_name: str | None,
) -> BoardConstraints:
    """Return a copy of `constraints` with `fabricator_profile` and safe defaults applied."""
    target_name = fab_name or constraints.fabricator_profile
    if not target_name:
        return constraints

    profile = get_fabricator_profile(target_name)
    updated = constraints.model_copy(deep=True)
    updated.fabricator_profile = profile.name
    if updated.board.edge_clearance_mm is None:
        updated.board.edge_clearance_mm = max(
            profile.default_edge_clearance_mm,
            profile.min_edge_clearance_mm,
        )
    if not updated.net_classes:
        updated.net_classes = {
            "default": {
                "track_width_mm": max(profile.default_track_width_mm, profile.min_track_width_mm),
                "clearance_mm": max(profile.default_clearance_mm, profile.min_clearance_mm),
            }
        }
    return updated


def resolve_layer_heights_mm(constraints: BoardConstraints) -> list[float] | None:
    """Return stackup copper layer heights (mm from top) for 4+ layer boards, or `None` (KB: `stackup-003`)."""
    layers = constraints.board.layers
    if layers < 4:
        return None
    custom = constraints.board.stackup.get("layer_heights_mm")
    if isinstance(custom, list) and len(custom) == layers:
        return [float(v) for v in custom]
    if layers == 4:
        if constraints.fabricator_profile:
            profile = get_fabricator_profile(constraints.fabricator_profile)
            return list(profile.stackup_heights_4l_mm)
        kb_heights = get_rule_thresholds("stackup-003").get("default_4l_heights_mm")
        if isinstance(kb_heights, list) and len(kb_heights) == 4:
            return [float(v) for v in kb_heights]
        return [0.0, 0.21, 1.39, 1.60]
    return None
