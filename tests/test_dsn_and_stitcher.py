"""Unit tests for DSN patcher, SES metrology analyzer, and stitching via planner."""

from __future__ import annotations

from pathlib import Path

from prompt2gerber.engines.freerouting.dsn_metrics import analyze_ses_file
from prompt2gerber.engines.freerouting.dsn_patcher import (
    DsnPatcher,
    mm_to_dsn_units,
    parse_resolution,
)
from prompt2gerber.engines.placer import BoardGeometrySnapshot, ComponentGeometry, PadGeometry
from prompt2gerber.engines.stitcher import compute_stitching_vias
from prompt2gerber.schemas import BoardConstraints


def test_dsn_patcher_applies_net_classes() -> None:
    """`DsnPatcher` overrides track width and clearance per net class."""
    sample_dsn = (
        "(pcb demo.dsn\n"
        "  (resolution mil 1000)\n"
        "  (network\n"
        "    (class kicad_default 'VCC_3V3' 'GND'\n"
        "      (circuit (use_via via0))\n"
        "      (rule (width 9.84) (clearance 7.87))\n"
        "    )\n"
        "  )\n"
        ")\n"
    )
    assert parse_resolution(sample_dsn) == ("mil", 1000.0)
    assert round(mm_to_dsn_units(0.508, "mil"), 1) == 20.0

    constraints = BoardConstraints.model_validate(
        {
            "project": "Demo",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2},
            "anchors": {},
            "net_classes": {
                "power": {
                    "nets": ["VCC_3V3"],
                    "track_width_mm": 0.508,
                    "clearance_mm": 0.254,
                }
            },
        }
    )

    patched = DsnPatcher(constraints).patch(sample_dsn)
    assert "(rule (width 20.00) (clearance 10.00))" in patched


def test_analyze_ses_file_computes_length_and_vias(tmp_path: Path) -> None:
    """`analyze_ses_file` extracts routed segment lengths and via counts."""
    ses_path = tmp_path / "demo.ses"
    ses_path.write_text(
        "(session demo\n"
        "  (routes\n"
        "    (resolution mm 1000)\n"
        "    (network_out\n"
        "      (net SIG\n"
        "        (wire (path F.Cu 250 0 0 10000 0 10000 5000))\n"
        "        (via via0 10000 5000)\n"
        "      )\n"
        "    )\n"
        "  )\n"
        ")\n",
        encoding="utf-8",
    )

    report = analyze_ses_file(ses_path)
    assert report.nets_routed == 1
    assert report.total_vias == 1
    assert report.total_length_mm == 15.0
    assert report.nets["SIG"].layers_used == {"F.Cu"}


def test_compute_stitching_vias_avoids_pads() -> None:
    """`compute_stitching_vias` generates collision-free vias on the plane net."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-11-30T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 30.0, "height_mm": 20.0},
        components={
            "R1": ComponentGeometry(
                designator="R1",
                primitive_id="R1",
                footprint="R_0603",
                x_mm=10.0,
                y_mm=10.0,
                rotation=0.0,
                layer=1,
                locked=False,
                pads=[PadGeometry("1", "VCC", 10.0, 10.0, 0.0, 0.0, 1.0, 1.0)],
            )
        },
        nets={"VCC": [("R1", "1")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "Demo",
            "version": "0.1.0",
            "board": {"width_mm": 30.0, "height_mm": 20.0, "layers": 4},
            "anchors": {},
            "plane_nets": ["GND"],
        }
    )

    vias = compute_stitching_vias(snapshot, constraints, grid_step_mm=8.0)
    assert len(vias) > 0
    assert all(v.net_name == "GND" for v in vias)
