"""Unit tests for simulated annealing placer and Pipeline 2 orchestration."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from prompt2gerber.engines.placer import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
    place_board,
)
from prompt2gerber.kicad.pcb_adapter import DrcReport
from prompt2gerber.pipeline2 import run_pipeline2
from prompt2gerber.scaffolder import scaffold_project
from prompt2gerber.schemas import BoardConstraints


def test_place_board_respects_anchors_and_avoids_overlaps() -> None:
    """`place_board` locks anchored components and places movable parts without overlap."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-11-30T00:00:00Z",
        components_count=3,
        pads_count=6,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "J1": ComponentGeometry(
                designator="J1",
                primitive_id="J1",
                footprint="Connector:Header",
                x_mm=5.0,
                y_mm=15.0,
                rotation=0.0,
                layer=1,
                locked=True,
                pads=[PadGeometry("1", "VCC", 5.0, 15.0, 0.0, 0.0, 1.5, 1.5)],
            ),
            "R1": ComponentGeometry(
                designator="R1",
                primitive_id="R1",
                footprint="Resistor_SMD:R_0603",
                x_mm=20.0,
                y_mm=15.0,
                rotation=0.0,
                layer=1,
                locked=False,
                pads=[
                    PadGeometry("1", "VCC", 19.2, 15.0, -0.8, 0.0, 0.8, 0.9),
                    PadGeometry("2", "SIG", 20.8, 15.0, 0.8, 0.0, 0.8, 0.9),
                ],
            ),
            "D1": ComponentGeometry(
                designator="D1",
                primitive_id="D1",
                footprint="LED_SMD:LED_0603",
                x_mm=20.0,
                y_mm=15.0,
                rotation=0.0,
                layer=1,
                locked=False,
                pads=[
                    PadGeometry("2", "SIG", 19.2, 15.0, -0.8, 0.0, 0.8, 0.9),
                    PadGeometry("1", "GND", 20.8, 15.0, 0.8, 0.0, 0.8, 0.9),
                ],
            ),
        },
        nets={"VCC": [("J1", "1"), ("R1", "1")], "SIG": [("R1", "2"), ("D1", "2")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "TestBoard",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2},
            "anchors": {"J1": {"x_mm": 5.0, "y_mm": 15.0, "rot_deg": 0.0}},
            "plane_nets": ["GND"],
        }
    )

    res = place_board(snapshot, constraints, iterations=500, seed=7)
    assert res.placements["J1"] == {"x_mm": 5.0, "y_mm": 15.0, "rot_deg": 0.0}
    assert res.overlaps == 0
    assert res.out_of_bounds == 0


def test_run_pipeline2_orchestration_mocked(tmp_path: Path) -> None:
    """`run_pipeline2` wires KiCad adapter, placer, and FreeRouting in sequence."""
    ws, _ = scaffold_project(tmp_path / "DemoPCB", agent="antigravity")
    pcb_file = ws / "DemoPCB.kicad_pcb"
    dsn_file = ws / "routing" / "DemoPCB.dsn"

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-11-30T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=3,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False),
            "D1": ComponentGeometry("D1", "D1", "LED_0603", 20.0, 10.0, 0.0, 1, False),
        },
        nets={"LED_ANODE": [("R1", "2"), ("D1", "2")]},
    )

    class _FakeRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, max_passes: int = 10) -> None:
            self.ses_path = ses_path

        def run(self) -> dict:
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session DemoPCB)", encoding="utf-8")
            return {"success": True, "summary": "100% routed with 0 violations"}

    drc_report = DrcReport(
        ok=True,
        violations_count=0,
        unconnected_count=0,
        raw_report_path=ws / "fab" / "reports" / "drc.json",
    )

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FreeRoutingRunner", _FakeRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=4),
        patch("prompt2gerber.pipeline2.run_drc", return_value=drc_report),
        patch(
            "prompt2gerber.pipeline2.export_gerbers_and_previews",
            return_value=(
                [ws / "fab" / "gerbers" / "DemoPCB-F_Cu.gbr"],
                [ws / "fab" / "gerbers" / "DemoPCB.drl"],
                ws / "fab" / "reports" / "board_preview.svg",
            ),
        ),
    ):
        res = run_pipeline2(ws, place_iterations=200, route_passes=2)

    assert res.drc.ok is True
    assert res.routing_metrics["success"] is True
    assert len(res.gerber_files) == 1
    assert len(res.drill_files) == 1
    assert json.loads((ws / "netlist.json").read_text(encoding="utf-8"))["project"] == "DemoPCB"
