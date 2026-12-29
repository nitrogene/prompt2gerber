"""Unit tests for plane island bridges and geometry helpers in `engines/stitcher.py`."""

from __future__ import annotations

import json
from pathlib import Path

from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
)
from prompt2gerber.engines.stitcher import (
    _extract_bracket_net,
    _parse_item_layer,
    _seg_to_seg_dist,
    compute_plane_island_bridges,
)
from prompt2gerber.schemas import BoardConstraints


def test_stitcher_parsing_and_segment_distance_helpers() -> None:
    assert _parse_item_layer("Track [GND] on F.Cu") == "F.Cu"
    assert _parse_item_layer("Pad [GND] on B.Cu") == "B.Cu"
    assert _parse_item_layer("Via [GND] on F.Cu - B.Cu") is None
    assert _extract_bracket_net("Pad 1 [GND] of U1") == "GND"
    assert _extract_bracket_net("No net here") is None
    assert _seg_to_seg_dist(0, 0, 10, 0, 5, -5, 5, 5) == 0.0
    assert abs(_seg_to_seg_dist(0, 0, 10, 0, 0, 3, 10, 3) - 3.0) < 1e-6
    assert abs(_seg_to_seg_dist(0, 0, 0, 0, 3, 4, 3, 4) - 5.0) < 1e-6


def test_compute_plane_island_bridges_creates_safe_bridge_and_skips_far(tmp_path: Path) -> None:
    report = tmp_path / "drc.json"
    report.write_text(
        json.dumps(
            {
                "unconnected_items": [
                    {
                        "items": [
                            {"description": "Pad 1 [GND] on F.Cu", "pos": {"x": 10.0, "y": 10.0}},
                            {"description": "Via [GND] on F.Cu", "pos": {"x": 10.5, "y": 10.0}},
                        ]
                    },
                    {
                        "items": [
                            {"description": "Pad 2 [GND] on F.Cu", "pos": {"x": 20.0, "y": 20.0}},
                            {"description": "Via [GND] on F.Cu", "pos": {"x": 25.0, "y": 20.0}},
                        ]
                    },
                    {
                        "items": [
                            {"description": "Pad 3 [SIG] on F.Cu", "pos": {"x": 5.0, "y": 5.0}},
                            {"description": "Pad 4 [SIG] on F.Cu", "pos": {"x": 5.2, "y": 5.0}},
                        ]
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-29T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=1,
        board_outline={"width_mm": 40.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry(
                designator="U1",
                primitive_id="U1",
                footprint="QFN",
                x_mm=10.0,
                y_mm=10.0,
                rotation=0.0,
                layer=1,
                locked=True,
                pads=[PadGeometry("1", "GND", 10.0, 10.0, 0.0, 0.0, 0.5, 0.5)],
            )
        },
        nets={"GND": [("U1", "1")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "BridgeDemo",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
            "plane_nets": ["GND"],
        }
    )

    bridges = compute_plane_island_bridges(report, snapshot, constraints, max_gap_mm=1.0)
    assert len(bridges) == 1
    assert bridges[0].net_name == "GND"
    assert bridges[0].layer == "F.Cu"
    assert abs(bridges[0].x2_mm - bridges[0].x1_mm - 0.5) < 1e-6

    # Missing report or empty plane_nets returns empty list safely.
    assert compute_plane_island_bridges(tmp_path / "missing.json", snapshot, constraints) == []
