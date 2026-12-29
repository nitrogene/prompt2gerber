"""Unit tests for extracted placer geometry and constraint-conflict helpers (`constraints_check.py`)."""

from __future__ import annotations

from prompt2gerber.engines.placer.constraints_check import (
    _pair_overlap_area,
    _polygon_area,
    _segment_intersects_rect,
    _tht_pad_world_boxes,
    find_fixed_constraint_conflicts,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
)
from prompt2gerber.schemas import BoardConstraints


def test_tht_pad_world_boxes_mirrors_bottom_layer_and_rotates() -> None:
    comp = ComponentGeometry(
        designator="BT1",
        primitive_id="BT1",
        footprint="Local:CR123",
        x_mm=20.0,
        y_mm=15.0,
        rotation=0.0,
        layer=2,
        locked=True,
        pads=[
            PadGeometry("1", "VBAT", 10.0, 17.0, -10.0, 2.0, 3.0, 3.0, drill_mm=1.6),
            PadGeometry("2", "GND", 30.0, 17.0, 10.0, 2.0, 3.0, 3.0, drill_mm=1.6),
        ],
    )
    boxes = _tht_pad_world_boxes(comp, 20.0, 15.0, 0.0, layer=2, margin_mm=0.25)
    assert len(boxes) == 2
    # Local +2.0 mm Y is mirrored to -2.0 mm on B.Cu (layer=2) -> center y=13.0.
    assert abs(((boxes[0][1] + boxes[0][3]) / 2.0) - 13.0) < 1e-6
    assert abs(((boxes[0][0] + boxes[0][2]) / 2.0) - 10.0) < 1e-6


def test_cross_side_tht_only_blocks_drill_pads_not_empty_body() -> None:
    cr123_box = (0.0, 5.0, 42.0, 25.0)
    cr123_tht_pads = [(1.0, 13.25, 4.5, 16.75), (37.5, 13.25, 41.0, 16.75)]
    middle_smd = (15.0, 10.0, 25.0, 20.0)
    pin_hit_smd = (0.0, 12.0, 5.0, 18.0)

    # Same side collides against full body.
    assert _pair_overlap_area(cr123_box, middle_smd, True, cr123_tht_pads, []) > 0.0
    # Cross side ignores empty middle region between THT pins.
    assert _pair_overlap_area(cr123_box, middle_smd, False, cr123_tht_pads, []) == 0.0
    # Cross side still blocks overlap with an actual THT drill pad.
    assert _pair_overlap_area(cr123_box, pin_hit_smd, False, cr123_tht_pads, []) > 0.0


def test_polygon_area_and_segment_rect_helpers() -> None:
    square = [[0.0, 0.0], [10.0, 0.0], [10.0, 5.0], [0.0, 5.0]]
    assert abs(_polygon_area(square) - 50.0) < 1e-6
    assert _segment_intersects_rect(0.0, 2.0, 10.0, 2.0, 3.0, 1.0, 4.0, 3.0)
    assert not _segment_intersects_rect(0.0, 0.0, 10.0, 0.0, 3.0, 1.0, 4.0, 3.0)


def test_find_fixed_constraint_conflicts_reports_exact_inset() -> None:
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-29T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=1,
        board_outline={"width_mm": 40.0, "height_mm": 30.0},
        components={
            "J1": ComponentGeometry(
                designator="J1",
                primitive_id="J1",
                footprint="Local:SD",
                x_mm=20.0,
                y_mm=1.0,
                rotation=0.0,
                layer=1,
                locked=True,
                pads=[PadGeometry("SH", "GND", 20.0, -0.13, 0.0, -1.13, 2.0, 2.0)],
                courtyard_w_mm=10.0,
                courtyard_h_mm=8.0,
            )
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "InsetTest",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4, "edge_clearance_mm": 0.5},
            "anchors": {"J1": {"x_mm": 20.0, "y_mm": 1.0, "rot_deg": 0.0, "edge_flush": "top"}},
        }
    )
    conflicts = find_fixed_constraint_conflicts(snapshot, constraints)
    assert any("by >= " in c and "J1" in c for c in conflicts)


def test_find_fixed_constraint_conflicts_covers_polygon_holes_and_saturation() -> None:
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-29T00:00:00Z",
        components_count=4,
        pads_count=0,
        nets_count=1,
        board_outline={"width_mm": 20.0, "height_mm": 20.0},
        components={
            f"U{i}": ComponentGeometry(
                designator=f"U{i}",
                primitive_id=f"U{i}",
                footprint="QFN",
                x_mm=10.0,
                y_mm=10.0,
                rotation=0.0,
                layer=1,
                locked=False,
                courtyard_w_mm=12.0,
                courtyard_h_mm=12.0,
            )
            for i in range(1, 5)
        },
        nets={"GND": [("U1", "1")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "SatDemo",
            "board": {
                "width_mm": 20.0,
                "height_mm": 20.0,
                "layers": 4,
                "outline_polygon_mm": [[0.0, 0.0], [10.0, 0.0]],  # degenerate polygon
                "mounting_holes": [
                    {"x_mm": 5.0, "y_mm": 5.0, "diameter_mm": 4.0},
                    {"x_mm": 6.0, "y_mm": 5.0, "diameter_mm": 4.0},  # overlaps MH1
                ],
            },
            "plane_nets": ["MISSING_PLANE"],
            "differential_pairs": [{"p": "DP", "n": "DN"}],
            "anchors": {"GHOST": {"x_mm": 5.0, "y_mm": 5.0, "rot_deg": 0.0}},
        }
    )
    conflicts = find_fixed_constraint_conflicts(snapshot, constraints)
    joined = "\n".join(conflicts)
    assert "outline_polygon_mm" in joined
    assert "GHOST" in joined
    assert "MISSING_PLANE" in joined
    assert "differential_pair" in joined
    assert "saturated" in joined
