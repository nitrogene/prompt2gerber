"""Unit tests for simulated annealing placer and Pipeline 2 orchestration."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from prompt2gerber.engines.placer import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
    PlacementResult,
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


def test_place_board_avoids_keepouts_and_mounting_holes() -> None:
    """`place_board` moves movable components out of `keepout_rects` and `mounting_holes`."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-02T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry(
                designator="R1",
                primitive_id="R1",
                footprint="Resistor_SMD:R_0603",
                x_mm=10.0,
                y_mm=5.0,
                rotation=0.0,
                layer=1,
                locked=False,
                pads=[
                    PadGeometry("1", "SIG", 9.2, 5.0, -0.8, 0.0, 0.8, 0.9),
                    PadGeometry("2", "GND", 10.8, 5.0, 0.8, 0.0, 0.8, 0.9),
                ],
                courtyard_w_mm=3.0,
                courtyard_h_mm=1.6,
            ),
        },
        nets={},
        keepout_rects=[(0.0, 0.0, 20.0, 15.0)],
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "TestKeepout",
            "version": "0.1.0",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 4,
                "mounting_holes": [{"x_mm": 30.0, "y_mm": 22.0, "diameter_mm": 3.2}],
            },
            "anchors": {},
            "plane_nets": ["GND"],
        }
    )

    res = place_board(snapshot, constraints, iterations=800, seed=42)
    assert res.overlaps == 0
    assert res.out_of_bounds == 0
    rx = res.placements["R1"]["x_mm"]
    ry = res.placements["R1"]["y_mm"]
    rot = res.placements["R1"]["rot_deg"]
    hx = 0.8 if round(rot) % 180 == 90 else 1.5
    hy = 1.5 if round(rot) % 180 == 90 else 0.8
    assert (rx - hx >= 20.0) or (ry - hy >= 15.0)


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
        def __init__(self, dsn_path: Path, ses_path: Path, max_passes: int = 10, **_kwargs) -> None:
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
        patch("prompt2gerber.pipeline2.FastRouteRunner", _FakeRunner),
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
        patch(
            "prompt2gerber.pipeline2.export_assembly_and_step",
            return_value=(
                ws / "fab" / "assembly" / "DemoPCB-cpl.csv",
                ws / "fab" / "assembly" / "DemoPCB-bom.csv",
                ws / "fab" / "DemoPCB.step",
            ),
        ),
    ):
        res = run_pipeline2(ws, place_iterations=200, route_passes=2)

    assert res.drc.ok is True
    assert res.routing_metrics["success"] is True
    assert len(res.gerber_files) == 1
    assert len(res.drill_files) == 1
    assert json.loads((ws / "netlist.json").read_text(encoding="utf-8"))["project"] == "DemoPCB"
    for key in (
        "init_pcb_sec",
        "placement_total_sec",
        "fastroute_total_sec",
        "ses_import_sec",
        "stitching_sec",
        "drc_sec",
        "export_sec",
        "total_sec",
    ):
        assert key in res.stage_timings_sec
        assert res.stage_timings_sec[key] >= 0.0
    assert len(res.stage_timings_sec["attempts"]) == 3
    assert res.stage_timings_sec["attempts"][0]["attempt"] == 1


def test_run_pipeline2_closed_loop_retries_on_unrouted(tmp_path: Path) -> None:
    """`run_pipeline2` retries placement with wider escape margin when `unrouted_items > 0`."""
    ws, _ = scaffold_project(tmp_path / "RetryPCB", agent="antigravity")
    pcb_file = ws / "RetryPCB.kicad_pcb"
    dsn_file = ws / "routing" / "RetryPCB.dsn"

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-02T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False),
            "D1": ComponentGeometry("D1", "D1", "LED_0603", 20.0, 10.0, 0.0, 1, False),
        },
        nets={"LED_ANODE": [("R1", "2"), ("D1", "2")]},
    )

    seen_margins: list[float] = []
    from prompt2gerber.engines.placer.annealer import place_board as real_place_board

    def _spy_place_board(*args, **kwargs):
        seen_margins.append(float(kwargs.get("routing_margin_mm", 0.0)))
        return real_place_board(*args, **kwargs)

    call_count = 0

    class _RetryingRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, max_passes: int = 10, **_kwargs) -> None:
            self.ses_path = ses_path

        def run(self) -> dict:
            nonlocal call_count
            call_count += 1
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session RetryPCB)", encoding="utf-8")
            if call_count == 1:
                return {"success": False, "unrouted_items": 3, "violations": 2, "summary": "Partial"}
            return {"success": True, "unrouted_items": 0, "violations": 0, "summary": "100% routed"}

    drc_report = DrcReport(
        ok=True,
        violations_count=0,
        unconnected_count=0,
        raw_report_path=ws / "fab" / "reports" / "drc.json",
    )

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board", side_effect=_spy_place_board),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _RetryingRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=2),
        patch("prompt2gerber.pipeline2.run_drc", return_value=drc_report),
        patch(
            "prompt2gerber.pipeline2.export_gerbers_and_previews",
            return_value=([], [], ws / "fab" / "reports" / "board_preview.svg"),
        ),
        patch(
            "prompt2gerber.pipeline2.export_assembly_and_step",
            return_value=(None, ws / "fab" / "assembly" / "RetryPCB-bom.csv", None),
        ),
    ):
        res = run_pipeline2(ws, place_iterations=100, route_passes=2, layout_retries=3)

    assert call_count == 2
    assert seen_margins == [0.0, 0.2]
    assert res.routing_metrics["unrouted_items"] == 0


def test_place_board_respects_outline_polygon() -> None:
    """`place_board` keeps movable components inside custom `outline_polygon_mm`."""
    l_poly = [[0.0, 0.0], [20.0, 0.0], [20.0, 15.0], [40.0, 15.0], [40.0, 30.0], [0.0, 30.0]]
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-02T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry(
                designator="R1",
                primitive_id="R1",
                footprint="Resistor_SMD:R_0603",
                x_mm=30.0,
                y_mm=5.0,
                rotation=0.0,
                layer=1,
                locked=False,
                pads=[
                    PadGeometry("1", "SIG", 29.2, 5.0, -0.8, 0.0, 0.8, 0.9),
                    PadGeometry("2", "GND", 30.8, 5.0, 0.8, 0.0, 0.8, 0.9),
                ],
                courtyard_w_mm=3.0,
                courtyard_h_mm=1.6,
            ),
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "LShapePlace",
            "version": "0.1.0",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 2,
                "outline_polygon_mm": l_poly,
            },
            "anchors": {},
            "plane_nets": ["GND"],
        }
    )

    res = place_board(snapshot, constraints, iterations=800, seed=42)
    assert res.overlaps == 0
    assert res.out_of_bounds == 0
    rx = res.placements["R1"]["x_mm"]
    ry = res.placements["R1"]["y_mm"]
    assert not (rx > 20.0 and ry < 15.0)


def test_place_board_allows_top_and_bottom_smd_overlap() -> None:
    """`place_board` allows SMD components on opposite sides (`top` vs `bottom`) at the same XY."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-02T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry(
                "U1", "U1", "SOT-23-6", 20.0, 15.0, 0.0, 1, True,
                pads=[PadGeometry("1", "VCC", 19.0, 15.0, -1.0, 0.0, 0.6, 0.6)],
                courtyard_w_mm=4.0, courtyard_h_mm=4.0,
            ),
            "C1": ComponentGeometry(
                "C1", "C1", "C_0603", 20.0, 15.0, 0.0, 1, True,
                pads=[PadGeometry("1", "VCC", 19.2, 15.0, -0.8, 0.0, 0.8, 0.9)],
                courtyard_w_mm=3.0, courtyard_h_mm=1.6,
            ),
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "DoubleSide",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
            "anchors": {
                "U1": {"x_mm": 20.0, "y_mm": 15.0, "rot_deg": 0.0, "side": "top"},
                "C1": {"x_mm": 20.0, "y_mm": 15.0, "rot_deg": 0.0, "side": "bottom"},
            },
            "plane_nets": ["GND"],
        }
    )

    res = place_board(snapshot, constraints, iterations=50)
    assert res.overlaps == 0
    assert res.placements["C1"]["side"] == "bottom"
    assert "side" not in res.placements["U1"]


def test_run_pipeline2_skips_freerouting_on_placement_overlap(tmp_path: Path) -> None:
    """`run_pipeline2` never launches FreeRouting when placement still has overlaps."""
    ws, _ = scaffold_project(tmp_path / "OverlapPCB", agent="antigravity")
    pcb_file = ws / "OverlapPCB.kicad_pcb"
    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-02T00:00:00Z",
        components_count=2,
        pads_count=2,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False),
            "D1": ComponentGeometry("D1", "D1", "LED_0603", 10.0, 10.0, 0.0, 1, False),
        },
        nets={},
    )
    bad_placement = PlacementResult(
        placements={"R1": {"x_mm": 10.0, "y_mm": 10.0, "rot_deg": 0.0}},
        hpwl_mm=0.0,
        overlaps=2,
        out_of_bounds=0,
    )

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board", return_value=bad_placement),
        patch("prompt2gerber.pipeline2.FastRouteRunner") as mock_runner,
    ):
        import pytest

        with pytest.raises(RuntimeError, match="Placement failed with 2 overlap"):
            run_pipeline2(ws, place_iterations=50, route_passes=2, layout_retries=2)

    mock_runner.assert_not_called()


def test_place_board_avoids_reentrant_polygon_notch_and_edge_clearance() -> None:
    """`place_board` keeps components clear of re-entrant polygon vertices and edge clearance."""
    # Rectangle 40x30 with a narrow re-entrant notch intruding at (20, 15)
    notched_poly = [
        [0.0, 0.0],
        [40.0, 0.0],
        [40.0, 30.0],
        [21.0, 30.0],
        [20.0, 15.0],
        [19.0, 30.0],
        [0.0, 30.0],
    ]
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-03T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry(
                "U1", "U1", "SOIC-8", 20.0, 16.0, 0.0, 1, False,
                pads=[
                    PadGeometry("1", "A", 18.0, 16.0, -2.0, 0.0, 0.6, 0.6),
                    PadGeometry("2", "B", 22.0, 16.0, 2.0, 0.0, 0.6, 0.6),
                ],
                courtyard_w_mm=6.0, courtyard_h_mm=5.0,
            ),
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "NotchTest",
            "version": "0.1.0",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 2,
                "edge_clearance_mm": 0.5,
                "outline_polygon_mm": notched_poly,
            },
            "anchors": {},
            "plane_nets": ["GND"],
        }
    )

    res = place_board(snapshot, constraints, iterations=800, seed=42)
    assert res.overlaps == 0
    assert res.out_of_bounds == 0


def test_run_pipeline2_aborts_on_fixed_anchor_vs_mounting_hole_conflict(tmp_path: Path) -> None:
    """`run_pipeline2` fails fast before placement when an anchor overlaps a mounting hole."""
    ws, _ = scaffold_project(tmp_path / "ConflictPCB", agent="antigravity")
    constraints_path = ws / "constraints.json"
    cons = json.loads(constraints_path.read_text(encoding="utf-8"))
    cons["board"]["mounting_holes"] = [{"id": "H2", "x_mm": 20.0, "y_mm": 15.0, "diameter_mm": 3.2}]
    cons["anchors"] = {"R1": {"x_mm": 21.0, "y_mm": 15.0, "rot_deg": 0.0}}
    constraints_path.write_text(json.dumps(cons), encoding="utf-8")

    pcb_file = ws / "ConflictPCB.kicad_pcb"
    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-03T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry(
                "R1", "R1", "R_0603", 21.0, 15.0, 0.0, 1, True,
                courtyard_w_mm=3.0, courtyard_h_mm=1.6,
            ),
        },
        nets={},
    )

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board") as mock_place,
    ):
        import pytest

        with pytest.raises(ValueError, match="anchor 'R1' overlaps mounting hole 'H2'"):
            run_pipeline2(ws, place_iterations=50, route_passes=2)

    mock_place.assert_not_called()


def test_find_fixed_constraint_conflicts_validates_all_rules() -> None:
    """`find_fixed_constraint_conflicts` catches unknown refs, bad polygons, holes, and net_classes."""
    from prompt2gerber.engines.placer.annealer import find_fixed_constraint_conflicts

    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-03T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={"R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False)},
        nets={"VCC": [("R1", "1")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "BadCons",
            "version": "0.1.0",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 2,
                "outline_polygon_mm": [[0.0, 0.0], [10.0, 0.0], [20.0, 0.0]],
                "mounting_holes": [{"id": "MH1", "x_mm": 0.5, "y_mm": 10.0, "diameter_mm": 3.2}],
            },
            "anchors": {"MISSING_U9": {"x_mm": 10.0, "y_mm": 10.0, "rot_deg": 0.0}},
            "plane_nets": ["MISSING_GND"],
            "net_classes": {"Tiny": {"nets": ["VCC"], "track_width_mm": 0.05, "clearance_mm": 0.05}},
        }
    )

    conflicts = find_fixed_constraint_conflicts(snapshot, constraints, net_names={"VCC"})
    joined = " | ".join(conflicts)
    assert "outline_polygon_mm" in joined
    assert "anchor 'MISSING_U9'" in joined
    assert "plane_net 'MISSING_GND'" in joined
    assert "mounting hole 'MH1'" in joined
    assert "net_class 'Tiny'" in joined


def test_place_board_auto_scales_iterations_for_dense_boards() -> None:
    """`place_board` scales iterations to at least `len(movable) * 150` by default."""
    comps = {
        f"R{i}": ComponentGeometry(f"R{i}", f"R{i}", "R_0603", 10.0, 10.0, 0.0, 1, False)
        for i in range(12)
    }
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-04T00:00:00Z",
        components_count=12,
        pads_count=24,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 40.0},
        components=comps,
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "ScaleTest",
            "version": "0.1.0",
            "board": {"width_mm": 50.0, "height_mm": 40.0, "layers": 2},
            "anchors": {},
            "plane_nets": ["GND"],
        }
    )

    from prompt2gerber.engines.placer.annealer import _IncrementalEvaluator

    orig_eval = _IncrementalEvaluator.evaluate_move
    with patch.object(
        _IncrementalEvaluator,
        "evaluate_move",
        autospec=True,
        side_effect=orig_eval,
    ) as spy_eval:
        res = place_board(snapshot, constraints, iterations=500, seed=42)

    assert res.overlaps == 0
    # 12 movable * 150 = 1800 incremental move evaluations
    assert spy_eval.call_count == 1800


def test_export_assembly_and_step_writes_grouped_bom_and_calls_kicad_cli(tmp_path: Path) -> None:
    """`export_assembly_and_step` writes grouped JLCPCB BOM CSV and runs KiCad pos/step exports."""
    from prompt2gerber.kicad.pcb_adapter import export_assembly_and_step
    from prompt2gerber.schemas import Netlist

    netlist = Netlist.model_validate(
        {
            "project": "Demo",
            "version": "1.0.0",
            "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "input"}},
            "functional_blocks": {"b": {"title": "B", "description": "B", "components": ["R1", "R2"]}},
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "mpn": "RC0603FR-0710KL",
                    "lcsc": "C25804",
                    "block": "b",
                    "role": "pullup",
                },
                "R2": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "mpn": "RC0603FR-0710KL",
                    "lcsc": "C25804",
                    "block": "b",
                    "role": "pullup",
                },
            },
            "nets": [{"name": "VCC_3V3", "connections": [{"ref": "R1", "pin": "1"}, {"ref": "R2", "pin": "1"}]}],
        }
    )

    pcb_file = tmp_path / "Demo.kicad_pcb"
    pcb_file.write_text("(kicad_pcb)", encoding="utf-8")
    fab_dir = tmp_path / "fab"

    def _fake_run(cmd, **kwargs):
        out_idx = cmd.index("--output") + 1
        out_path = Path(cmd[out_idx])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("demo", encoding="utf-8")

        class _R:
            returncode = 0

        return _R()

    with (
        patch("prompt2gerber.kicad.pcb_adapter._require_kicad_tools", return_value=(Path("kicad-cli"), Path("py"), Path("fp"))),
        patch("prompt2gerber.kicad.pcb_adapter.subprocess.run", side_effect=_fake_run) as mock_run,
    ):
        cpl, bom, step = export_assembly_and_step(pcb_file, netlist, fab_dir)

    assert cpl == (fab_dir / "assembly" / "Demo-cpl.csv").resolve()
    assert step == (fab_dir / "Demo.step").resolve()
    assert bom.is_file()
    bom_text = bom.read_text(encoding="utf-8")
    assert "Comment,Designator,Footprint,MPN,LCSC Part #,Quantity" in bom_text
    assert '10k,"R1, R2",Resistor_SMD:R_0603_1608Metric,RC0603FR-0710KL,C25804,2' in bom_text
    assert mock_run.call_count == 2


def test_export_gerbers_skips_svg_when_disabled(tmp_path: Path) -> None:
    """`export_gerbers_and_previews(..., export_svg=False)` skips the SVG kicad-cli call."""
    from prompt2gerber.kicad.pcb_adapter import export_gerbers_and_previews

    pcb_file = tmp_path / "Demo.kicad_pcb"
    pcb_file.write_text("(kicad_pcb)", encoding="utf-8")
    g_dir = tmp_path / "gerbers"
    r_dir = tmp_path / "reports"

    with (
        patch("prompt2gerber.kicad.pcb_adapter._require_kicad_tools", return_value=(Path("kicad-cli"), Path("py"), Path("fp"))),
        patch("prompt2gerber.kicad.pcb_adapter.subprocess.run") as mock_run,
    ):
        _, _, svg_path = export_gerbers_and_previews(
            pcb_path=pcb_file,
            gerbers_dir=g_dir,
            reports_dir=r_dir,
            layers=2,
            export_svg=False,
        )

    assert svg_path is None
    assert mock_run.call_count == 2
    subcmds = [call.args[0][3] for call in mock_run.call_args_list]
    assert subcmds == ["gerbers", "drill"]


def test_cli_default_build_preset(tmp_path: Path) -> None:
    """`pcb build` uses thorough defaults and allows overriding iterations/passes."""
    from typer.testing import CliRunner

    from prompt2gerber.cli import app
    from prompt2gerber.engines.placer.annealer import PlacementResult
    from prompt2gerber.kicad.pcb_adapter import DrcReport
    from prompt2gerber.pipeline2 import Pipeline2Result

    runner = CliRunner()
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "netlist.json").write_text("{}", encoding="utf-8")

    dummy_result = Pipeline2Result(
        workspace=ws,
        pcb_file=ws / "ws.kicad_pcb",
        dsn_file=ws / "routing" / "ws.dsn",
        ses_file=ws / "routing" / "ws.ses",
        placement=PlacementResult(placements={}, hpwl_mm=1.0, overlaps=0, out_of_bounds=0),
        routing_metrics={"summary": "ok"},
        ses_metrology=None,
        stitching_vias_added=0,
        drc=DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=ws / "drc.json"),
        gerber_files=[],
        drill_files=[],
        svg_preview=None,
    )

    with patch("prompt2gerber.cli.run_pipeline2", return_value=dummy_result) as mock_p2:
        res_default = runner.invoke(app, ["pcb", "build", str(ws)])
        assert res_default.exit_code == 0, res_default.output
        assert mock_p2.call_args.kwargs["place_iterations"] == 4000
        assert mock_p2.call_args.kwargs["route_passes"] == 20
        assert mock_p2.call_args.kwargs["layout_retries"] == 3
        assert mock_p2.call_args.kwargs["export_svg"] is True
        assert mock_p2.call_args.kwargs["multi_start"] is None
        assert mock_p2.call_args.kwargs["max_time_sec"] is None
        assert mock_p2.call_args.kwargs["max_bend_angle"] == 45

        res_custom = runner.invoke(app, ["pcb", "build", str(ws), "--iterations", "800", "--passes", "6", "--max-time", "0"])
        assert res_custom.exit_code == 0, res_custom.output
        assert mock_p2.call_args.kwargs["place_iterations"] == 800
        assert mock_p2.call_args.kwargs["route_passes"] == 6
        assert mock_p2.call_args.kwargs["max_time_sec"] == 0


def test_find_fixed_constraint_conflicts_allows_colocated_mounting_hole_anchor() -> None:
    """A `MountingHole` component anchored at the same coordinate as `mounting_holes` is not a conflict."""
    from prompt2gerber.engines.placer.annealer import find_fixed_constraint_conflicts

    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-04T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=0,
        board_outline={"width_mm": 50.0, "height_mm": 40.0},
        components={
            "H1": ComponentGeometry(
                designator="H1",
                primitive_id="H1",
                footprint="MountingHole:MountingHole_3.2mm_M3",
                x_mm=5.5,
                y_mm=34.5,
                rotation=0.0,
                layer=1,
                locked=True,
                courtyard_w_mm=6.4,
                courtyard_h_mm=6.4,
            )
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "HoleDemo",
            "board": {
                "width_mm": 50.0,
                "height_mm": 40.0,
                "layers": 2,
                "mounting_holes": [{"id": "MH1", "x_mm": 5.5, "y_mm": 34.5, "diameter_mm": 3.2}],
            },
            "anchors": {"H1": {"x_mm": 5.5, "y_mm": 34.5, "rot_deg": 0.0}},
        }
    )

    assert find_fixed_constraint_conflicts(snapshot, constraints) == []


def test_find_fixed_constraint_conflicts_checks_anchor_pad_edge_clearance() -> None:
    """Fixed anchors must respect `board.edge_clearance_mm` unless `edge_flush` is set."""
    from prompt2gerber.engines.placer.annealer import find_fixed_constraint_conflicts

    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-04T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=0,
        board_outline={"width_mm": 50.0, "height_mm": 40.0},
        components={
            "U4": ComponentGeometry(
                designator="U4",
                primitive_id="U4",
                footprint="RF_Module:ESP32-C6-MINI-1",
                x_mm=10.0,
                y_mm=1.0,
                rotation=0.0,
                layer=1,
                locked=True,
                pads=[PadGeometry("1", "GND", 10.0, 0.4, 0.0, -0.6, 0.5, 0.5)],
                courtyard_w_mm=13.0,
                courtyard_h_mm=16.0,
            )
        },
        nets={},
    )
    bad = BoardConstraints.model_validate(
        {
            "project": "EdgeDemo",
            "board": {"width_mm": 50.0, "height_mm": 40.0, "layers": 2, "edge_clearance_mm": 0.6},
            "anchors": {"U4": {"x_mm": 10.0, "y_mm": 1.0, "rot_deg": 0.0}},
        }
    )
    conflicts = find_fixed_constraint_conflicts(snapshot, bad)
    assert any("anchor 'U4' pad '1' violates edge_clearance_mm=0.6" in c for c in conflicts)

    flush_ok = BoardConstraints.model_validate(
        {
            "project": "EdgeDemo",
            "board": {"width_mm": 50.0, "height_mm": 40.0, "layers": 2, "edge_clearance_mm": 0.6},
            "anchors": {"U4": {"x_mm": 10.0, "y_mm": 1.0, "rot_deg": 0.0, "edge_flush": "top"}},
        }
    )
    assert find_fixed_constraint_conflicts(snapshot, flush_ok) == []

    flush_outside = BoardConstraints.model_validate(
        {
            "project": "EdgeDemo",
            "board": {"width_mm": 50.0, "height_mm": 40.0, "layers": 2, "edge_clearance_mm": 0.6},
            "anchors": {"U4": {"x_mm": 10.0, "y_mm": 0.2, "rot_deg": 0.0, "edge_flush": "top"}},
        }
    )
    assert any(
        "outside board outline" in c for c in find_fixed_constraint_conflicts(snapshot, flush_outside)
    )


def test_evaluate_catches_long_polygon_edge_crossing_box() -> None:
    """`_evaluate` flags `out_of_bounds` when a long polygon edge crosses a component box."""
    from prompt2gerber.engines.placer.annealer import _evaluate

    poly = [[0.0, 0.0], [50.0, 0.0], [50.0, 40.0], [0.0, 40.0]]
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-04T00:00:00Z",
        components_count=1,
        pads_count=0,
        nets_count=0,
        board_outline={"width_mm": 50.0, "height_mm": 40.0},
        components={
            "U2": ComponentGeometry(
                designator="U2",
                primitive_id="U2",
                footprint="Package_SO:SOIC-8",
                x_mm=25.0,
                y_mm=0.2,
                rotation=0.0,
                layer=1,
                locked=False,
                courtyard_w_mm=6.0,
                courtyard_h_mm=6.0,
            )
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "PolyEdge",
            "board": {
                "width_mm": 50.0,
                "height_mm": 40.0,
                "layers": 2,
                "edge_clearance_mm": 0.5,
                "outline_polygon_mm": poly,
            },
        }
    )
    _, _, _, oob = _evaluate({"U2": (25.0, 0.2, 0.0)}, snapshot, constraints, manifest=None)
    assert oob == 1
    _, _, _, oob_ok = _evaluate({"U2": (25.0, 10.0, 0.0)}, snapshot, constraints, manifest=None)
    assert oob_ok == 0


def test_place_board_splits_oob_free_and_oob_anchored() -> None:
    """`place_board` separates intentional edge-anchored OOB from free component OOB."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-26T00:00:00Z",
        components_count=2,
        pads_count=0,
        nets_count=0,
        board_outline={"width_mm": 40.0, "height_mm": 30.0},
        components={
            "J1": ComponentGeometry(
                designator="J1",
                primitive_id="J1",
                footprint="Connector_USB:USB_C",
                x_mm=20.0,
                y_mm=0.2,
                rotation=0.0,
                layer=1,
                locked=True,
                courtyard_w_mm=9.0,
                courtyard_h_mm=7.0,
            ),
            "R1": ComponentGeometry(
                designator="R1",
                primitive_id="R1",
                footprint="Resistor_SMD:R_0603_1608Metric",
                x_mm=20.0,
                y_mm=15.0,
                rotation=0.0,
                layer=1,
                locked=False,
                courtyard_w_mm=3.0,
                courtyard_h_mm=2.0,
            ),
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "OobSplit",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 2,
                "edge_clearance_mm": 0.5,
            },
            "anchors": {"J1": {"x_mm": 20.0, "y_mm": 0.2, "rotation_deg": 0.0}},
        }
    )
    res = place_board(snapshot, constraints, iterations=200, seed=7)
    assert res.oob_free == 0
    assert res.oob_anchored == 1
    assert res.out_of_bounds == 1


def test_run_pipeline2_diagnose_targets_congested_components_and_stops_on_blocked(
    tmp_path: Path,
) -> None:
    """`run_pipeline2` expands margins only for congested parts and stops early when blocked."""
    ws, _ = scaffold_project(tmp_path / "DiagPCB", agent="antigravity")
    pcb_file = ws / "DiagPCB.kicad_pcb"
    dsn_file = ws / "routing" / "DiagPCB.dsn"

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-10T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False),
            "D1": ComponentGeometry("D1", "D1", "LED_0603", 20.0, 10.0, 0.0, 1, False),
        },
        nets={"LED_ANODE": [("R1", "2"), ("D1", "2")]},
    )

    seen_calls: list[tuple[float, dict[str, float] | None]] = []
    from prompt2gerber.engines.placer.annealer import place_board as real_place_board

    def _spy_place_board(*args, **kwargs):
        seen_calls.append(
            (float(kwargs.get("routing_margin_mm", 0.0)), kwargs.get("extra_margins_mm"))
        )
        return real_place_board(*args, **kwargs)

    drc_report = DrcReport(
        ok=True,
        violations_count=0,
        unconnected_count=0,
        raw_report_path=ws / "fab" / "reports" / "drc.json",
    )

    class _CongestedThenRoutedRunner:
        calls = 0

        def __init__(self, dsn_path: Path, ses_path: Path, **_kwargs) -> None:
            self.ses_path = ses_path

        def run(self, **_kwargs) -> dict:
            type(self).calls += 1
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session DiagPCB)", encoding="utf-8")
            if type(self).calls == 1:
                return {
                    "success": False,
                    "unrouted_items": 1,
                    "violations": 0,
                    "summary": "Partial",
                    "diagnosis": {"congestion": 1, "blocked": 0, "ignored": 0},
                    "unrouted_details": [
                        {
                            "net": "LED_ANODE",
                            "from": {"kind": "pin", "component": "R1", "pin": "2"},
                            "to": {"kind": "pin", "component": "D1", "pin": "2"},
                            "diagnosis": {"class": "congestion"},
                        }
                    ],
                }
            return {"success": True, "unrouted_items": 0, "violations": 0, "summary": "100% routed"}

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board", side_effect=_spy_place_board),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _CongestedThenRoutedRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=2),
        patch("prompt2gerber.pipeline2.run_drc", return_value=drc_report),
        patch(
            "prompt2gerber.pipeline2.export_gerbers_and_previews",
            return_value=([], [], ws / "fab" / "reports" / "board_preview.svg"),
        ),
        patch(
            "prompt2gerber.pipeline2.export_assembly_and_step",
            return_value=(None, ws / "fab" / "assembly" / "DiagPCB-bom.csv", None),
        ),
    ):
        res = run_pipeline2(ws, place_iterations=100, route_passes=2, layout_retries=3)

    assert res.routing_metrics["unrouted_items"] == 0
    assert seen_calls == [(0.0, None), (0.0, {"D1": 0.3, "R1": 0.3})]

    # Now verify early stop when all unrouted connections are blocked by geometry/rules.
    class _BlockedRunner:
        calls = 0

        def __init__(self, dsn_path: Path, ses_path: Path, **_kwargs) -> None:
            self.ses_path = ses_path

        def run(self, **_kwargs) -> dict:
            type(self).calls += 1
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session DiagPCB)", encoding="utf-8")
            return {
                "success": False,
                "unrouted_items": 1,
                "violations": 0,
                "summary": "Partial",
                "diagnosis": {"congestion": 0, "blocked": 1, "ignored": 0},
                "unrouted_details": [
                    {
                        "net": "LED_ANODE",
                        "from": {"kind": "pin", "component": "R1", "pin": "2"},
                        "to": {"kind": "pin", "component": "D1", "pin": "2"},
                        "diagnosis": {
                            "class": "blocked",
                            "from_alone": {"state": "Failed", "details": "Blocked by edge rule"},
                        },
                    }
                ],
            }

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board", side_effect=real_place_board),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _BlockedRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=2),
        patch("prompt2gerber.pipeline2.run_drc", return_value=drc_report),
        patch(
            "prompt2gerber.pipeline2.export_gerbers_and_previews",
            return_value=([], [], ws / "fab" / "reports" / "board_preview.svg"),
        ),
        patch(
            "prompt2gerber.pipeline2.export_assembly_and_step",
            return_value=(None, ws / "fab" / "assembly" / "DiagPCB-bom.csv", None),
        ),
    ):
        run_pipeline2(ws, place_iterations=100, route_passes=2, layout_retries=3)

    assert _BlockedRunner.calls == 3


def test_find_fixed_constraint_conflicts_enforces_015mm_anchor_gap() -> None:
    """`find_fixed_constraint_conflicts` flags anchors closer than the 0.15mm courtyard margin."""
    from prompt2gerber.engines.placer.annealer import find_fixed_constraint_conflicts

    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-10T00:00:00Z",
        components_count=2,
        pads_count=0,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "U1", "SOIC-8", 10.0, 15.0, 0.0, 1, True, courtyard_w_mm=4.0, courtyard_h_mm=4.0),
            "J1": ComponentGeometry("J1", "J1", "Conn", 14.08, 15.0, 0.0, 1, True, courtyard_w_mm=4.0, courtyard_h_mm=4.0),
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "GapTest",
            "board": {"width_mm": 50.0, "height_mm": 30.0, "layers": 2},
            "anchors": {
                "U1": {"x_mm": 10.0, "y_mm": 15.0, "rot_deg": 0},
                "J1": {"x_mm": 14.08, "y_mm": 15.0, "rot_deg": 0},
            },
        }
    )
    conflicts = find_fixed_constraint_conflicts(snapshot, constraints)
    assert any("anchor 'U1' overlaps anchor 'J1'" in c for c in conflicts)


def test_place_board_does_not_inflate_fixed_anchors_into_overlap() -> None:
    """`place_board` with `routing_margin_mm > 0` must not inflate fixed anchors into each other."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-10T00:00:00Z",
        components_count=2,
        pads_count=0,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "U1", "SOIC-8", 10.0, 15.0, 0.0, 1, True, courtyard_w_mm=4.0, courtyard_h_mm=4.0),
            "J1": ComponentGeometry("J1", "J1", "Conn", 14.25, 15.0, 0.0, 1, True, courtyard_w_mm=4.0, courtyard_h_mm=4.0),
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "AnchorMargin",
            "board": {"width_mm": 50.0, "height_mm": 30.0, "layers": 2},
            "anchors": {
                "U1": {"x_mm": 10.0, "y_mm": 15.0, "rot_deg": 0},
                "J1": {"x_mm": 14.25, "y_mm": 15.0, "rot_deg": 0},
            },
        }
    )
    res = place_board(snapshot, constraints, iterations=50, routing_margin_mm=0.5)
    assert res.overlaps == 0


def test_parse_drc_repair_targets_and_pipeline2_post_drc_repair(tmp_path: Path) -> None:
    """`parse_drc_repair_targets` and `run_pipeline2` repair stitching-via & starved-thermal DRC errors."""
    import json

    from prompt2gerber.kicad.pcb_adapter import parse_drc_repair_targets

    drc_json = tmp_path / "drc.json"
    drc_json.write_text(
        json.dumps(
            {
                "violations": [
                    {
                        "type": "starved_thermal",
                        "items": [
                            {"description": "Zone [GND] sur In1.Cu, priorité 0", "pos": {"x": 8.2, "y": 0.0}},
                            {"description": "Pad 1 [GND] de J1", "pos": {"x": 45.55, "y": 18.2}},
                        ],
                    },
                    {
                        "type": "clearance",
                        "items": [
                            {"description": "Via [GND]", "pos": {"x": 12.5, "y": 20.0}},
                            {"description": "Track", "pos": {"x": 12.7, "y": 20.0}},
                        ],
                    },
                ],
                "unconnected_items": [],
            }
        ),
        encoding="utf-8",
    )
    remove_vias, thermal_layers = parse_drc_repair_targets(
        drc_json,
        [{"x_mm": 12.5, "y_mm": 20.0}, {"x_mm": 30.0, "y_mm": 10.0}],
    )
    assert remove_vias == [(12.5, 20.0)]
    assert thermal_layers == {"In1.Cu"}

    ws, _ = scaffold_project(tmp_path / "DrcRepairPCB", agent="antigravity")
    pcb_file = ws / "DrcRepairPCB.kicad_pcb"
    dsn_file = ws / "routing" / "DrcRepairPCB.dsn"
    reports_drc = ws / "fab" / "reports" / "drc.json"
    reports_drc.parent.mkdir(parents=True, exist_ok=True)
    reports_drc.write_text("{}", encoding="utf-8")

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-10T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False),
            "D1": ComponentGeometry("D1", "D1", "LED_0603", 20.0, 10.0, 0.0, 1, False),
        },
        nets={"LED_ANODE": [("R1", "2"), ("D1", "2")]},
    )

    class _CleanRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, **_kwargs) -> None:
            self.ses_path = ses_path

        def run(self, **_kwargs) -> dict:
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session DrcRepairPCB)", encoding="utf-8")
            return {"success": True, "unrouted_items": 0, "violations": 0, "summary": "100% routed"}

    drc_calls = 0

    def _mock_run_drc(_pcb: Path, _rep: Path) -> DrcReport:
        nonlocal drc_calls
        drc_calls += 1
        if drc_calls == 1:
            return DrcReport(ok=False, violations_count=2, unconnected_count=0, raw_report_path=reports_drc)
        return DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=reports_drc)

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _CleanRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=5),
        patch("prompt2gerber.pipeline2.run_drc", side_effect=_mock_run_drc),
        patch("prompt2gerber.pipeline2.repair_drc_violations", return_value=(1, 1)) as mock_repair,
        patch(
            "prompt2gerber.pipeline2.export_gerbers_and_previews",
            return_value=([], [], ws / "fab" / "reports" / "board_preview.svg"),
        ),
        patch(
            "prompt2gerber.pipeline2.export_assembly_and_step",
            return_value=(None, ws / "fab" / "assembly" / "DrcRepairPCB-bom.csv", None),
        ),
    ):
        res = run_pipeline2(ws, place_iterations=100, route_passes=2, layout_retries=1)

    mock_repair.assert_called_once()
    assert drc_calls == 2
    assert res.drc.ok is True
    assert res.stitching_vias_added == 4


def test_place_board_allow_bottom_passives_resolves_tight_board() -> None:
    """`place_board(..., allow_bottom_passives=True)` flips a passive to `B.Cu` when `F.Cu` is full."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-10T00:00:00Z",
        components_count=2,
        pads_count=2,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 10.0, "height_mm": 10.0},
        components={
            "U1": ComponentGeometry(
                "U1", "U1", "QFN-16", 5.0, 5.0, 0.0, 1, True, courtyard_w_mm=8.0, courtyard_h_mm=8.0
            ),
            "C1": ComponentGeometry(
                "C1", "C1", "C_0603", 5.0, 5.0, 0.0, 1, False, courtyard_w_mm=3.0, courtyard_h_mm=2.0
            ),
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "TightBottom",
            "board": {"width_mm": 10.0, "height_mm": 10.0, "layers": 2},
            "anchors": {"U1": {"x_mm": 5.0, "y_mm": 5.0, "rot_deg": 0}},
        }
    )

    res_single = place_board(snapshot, constraints, iterations=200, seed=42, allow_bottom_passives=False)
    assert res_single.overlaps == 1
    assert "side" not in res_single.placements["C1"]

    res_double = place_board(snapshot, constraints, iterations=400, seed=42, allow_bottom_passives=True)
    assert res_double.overlaps == 0
    assert res_double.placements["C1"].get("side") == "bottom"


def test_pcb_cli_interactive_double_sided_confirmation(tmp_path: Path) -> None:
    """`pcb build` prompts to retry with `--double-sided` when single-sided fails interactively."""
    from typer.testing import CliRunner

    from prompt2gerber.cli import app
    from prompt2gerber.pipeline2 import Pipeline2Result

    ws, _ = scaffold_project(tmp_path / "ConfirmDouble", agent="antigravity")
    dummy_res = Pipeline2Result(
        workspace=ws,
        pcb_file=ws / "ConfirmDouble.kicad_pcb",
        dsn_file=ws / "routing" / "ConfirmDouble.dsn",
        ses_file=ws / "routing" / "ConfirmDouble.ses",
        placement=PlacementResult(placements={}, hpwl_mm=10.0, overlaps=0, out_of_bounds=0),
        routing_metrics={"summary": "100% routed"},
        ses_metrology=None,
        stitching_vias_added=0,
        drc=DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=ws / "drc.json"),
        gerber_files=[],
        drill_files=[],
        svg_preview=None,
    )

    calls: list[bool] = []

    def _mock_p2(*_args, **kwargs):
        allow_bottom = bool(kwargs.get("allow_bottom_passives", False))
        calls.append(allow_bottom)
        if not allow_bottom:
            raise RuntimeError("Placement failed. Re-run with --double-sided to allow placing passives on B.Cu.")
        return dummy_res

    cli_runner = CliRunner()
    with (
        patch("prompt2gerber.cli.run_pipeline2", side_effect=_mock_p2),
        patch("prompt2gerber.cli.pcb._is_interactive_tty", return_value=True),
        patch("prompt2gerber.cli.pcb.typer.confirm", return_value=True) as mock_confirm,
    ):
        res = cli_runner.invoke(app, ["pcb", "build", str(ws)])

    assert res.exit_code == 0, res.output
    mock_confirm.assert_called_once()
    assert calls == [False, True]


def test_adaptive_routing_budget_scales_with_difficulty_and_retries() -> None:
    """Simple boards start fast (`multi_start=1`, 180s) and escalate automatically on retries."""
    from prompt2gerber.cli.common import resolve_build_preset
    from prompt2gerber.pipeline2 import _is_complex_board, _resolve_attempt_routing_budget

    assert resolve_build_preset(iterations=None, passes=None)[4] is None

    simple_c = BoardConstraints.model_validate(
        {"project": "Simple", "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2}}
    )
    assert _is_complex_board(12, simple_c, fanout_enabled=False) is False
    assert _is_complex_board(12, simple_c, fanout_enabled=True) is True
    assert _is_complex_board(40, simple_c, fanout_enabled=False) is True

    # Simple board: attempt 0 is fast (1, 180s), retry escalates to (4, 300s)
    assert _resolve_attempt_routing_budget(
        0,
        is_complex=False,
        explicit_multi_start=None,
        explicit_max_time_sec=None,
        adaptive_max_time_sec=300,
    ) == (1, 180)
    assert _resolve_attempt_routing_budget(
        1,
        is_complex=False,
        explicit_multi_start=None,
        explicit_max_time_sec=None,
        adaptive_max_time_sec=300,
    ) == (4, 300)

    # Complex board: attempt 0 starts at (2, 240s), retry escalates to (4, 600s)
    assert _resolve_attempt_routing_budget(
        0,
        is_complex=True,
        explicit_multi_start=None,
        explicit_max_time_sec=None,
        adaptive_max_time_sec=600,
    ) == (2, 240)
    assert _resolve_attempt_routing_budget(
        1,
        is_complex=True,
        explicit_multi_start=None,
        explicit_max_time_sec=None,
        adaptive_max_time_sec=600,
    ) == (4, 600)

    # Explicit overrides are preserved
    assert _resolve_attempt_routing_budget(
        0,
        is_complex=False,
        explicit_multi_start=3,
        explicit_max_time_sec=0,
        adaptive_max_time_sec=300,
    ) == (3, None)


def test_require_initialized_workspace_suggests_child_projects(tmp_path: Path) -> None:
    """Running `pcb ui` or `pcb build` in a parent directory points to initialized subdirectories."""
    from typer.testing import CliRunner

    from prompt2gerber.cli import app
    from prompt2gerber.cli.common import require_initialized_workspace

    ws, _ = scaffold_project(tmp_path / "MotorDriver", agent="antigravity")
    assert require_initialized_workspace(ws) == ws.resolve()

    cli_runner = CliRunner()
    res = cli_runner.invoke(app, ["pcb", "ui", str(tmp_path), "--no-browser"])
    assert res.exit_code == 1
    assert "Not an initialized prompt2gerber workspace" in res.output
    assert "MotorDriver" in res.output

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    res_empty = cli_runner.invoke(app, ["pcb", "build", str(empty_dir)])
    assert res_empty.exit_code == 1
    assert "--init" in res_empty.output


def test_pipeline2_restores_best_attempt_when_best_has_zero_overlaps(tmp_path: Path) -> None:
    """B1 regression: best attempt (overlaps=0, unrouted=2) is restored if retry is worse (unrouted=5)."""
    from prompt2gerber.kicad.pcb_adapter import DrcReport
    from prompt2gerber.pipeline2 import run_pipeline2

    ws, _ = scaffold_project(tmp_path / "RollbackPCB", agent="antigravity")
    pcb_file = ws / "RollbackPCB.kicad_pcb"
    dsn_file = ws / "routing" / "RollbackPCB.dsn"
    pcb_file.write_text("(kicad_pcb)", encoding="utf-8")

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-15T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={"R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False)},
        nets={"SIG": [("R1", "1")]},
    )

    place_calls: list[dict] = []

    def _mock_place_board(**kwargs):
        seed = kwargs.get("seed", 42)
        x_val = 11.0 if seed == 42 else 22.0
        return PlacementResult(
            placements={"R1": {"x_mm": x_val, "y_mm": 10.0, "rot_deg": 0.0}},
            hpwl_mm=5.0,
            overlaps=0,
            out_of_bounds=0,
        )

    def _mock_apply_placement(_pcb: Path, placements: dict) -> int:
        place_calls.append(placements)
        return 1

    runner_attempt = 0

    class _WorseRetryRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, **_kwargs) -> None:
            self.ses_path = ses_path

        def run(self, **_kwargs) -> dict:
            nonlocal runner_attempt
            runner_attempt += 1
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            if runner_attempt == 1:
                self.ses_path.write_text("(session attempt0)", encoding="utf-8")
                return {"success": False, "unrouted_items": 2, "violations": 0, "summary": "2 unrouted"}
            self.ses_path.write_text("(session attempt1)", encoding="utf-8")
            return {"success": False, "unrouted_items": 5, "violations": 0, "summary": "5 unrouted"}

    imported_ses_contents: list[str] = []

    def _mock_import_ses(pcb_p: Path, ses_p: Path, **_kwargs) -> Path:
        imported_ses_contents.append(ses_p.read_text(encoding="utf-8"))
        return pcb_p

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board", side_effect=_mock_place_board),
        patch("prompt2gerber.pipeline2.apply_placement", side_effect=_mock_apply_placement),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _WorseRetryRunner),
        patch("prompt2gerber.pipeline2.import_ses", side_effect=_mock_import_ses),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=0),
        patch(
            "prompt2gerber.pipeline2.polish_board_dfm",
            return_value={"teardrops_enabled": 0, "silkscreen_moved": 0},
        ),
        patch(
            "prompt2gerber.pipeline2.run_drc",
            return_value=DrcReport(
                ok=True, violations_count=0, unconnected_count=0, raw_report_path=ws / "drc.json"
            ),
        ),
        patch("prompt2gerber.pipeline2.export_gerbers_and_previews", return_value=([], [], None)),
        patch("prompt2gerber.pipeline2.export_assembly_and_step", return_value=(None, None, None)),
    ):
        res = run_pipeline2(ws, place_iterations=100, route_passes=2, layout_retries=2)

    assert len(place_calls) == 3
    assert place_calls[-1]["R1"]["x_mm"] == 11.0
    assert imported_ses_contents == ["(session attempt0)"]
    assert res.routing_metrics["unrouted_items"] == 2


def test_pcbnew_build_and_plane_scripts_enforce_pads_and_plane_order() -> None:
    """B2 & B3 regression: unknown pads raise ValueError and `plane_nets[0]` is never re-sorted."""
    from prompt2gerber.kicad.pcb_adapter import _PCBNEW_BUILD_SCRIPT, _PCBNEW_SES_IMPORT_SCRIPT

    assert "not found on PCB" in _PCBNEW_BUILD_SCRIPT
    assert "available pads:" in _PCBNEW_BUILD_SCRIPT
    assert "sorted(plane_nets)" not in _PCBNEW_SES_IMPORT_SCRIPT
    assert "plane_nets[0]" in _PCBNEW_SES_IMPORT_SCRIPT
    assert "pcbnew.In2_Cu" in _PCBNEW_SES_IMPORT_SCRIPT


def test_rip_nets_from_ses_and_parse_drc_reroute_nets(tmp_path: Path) -> None:
    """`rip_nets_from_ses` strips only violating nets and `parse_drc_reroute_nets` skips pad-edge violations."""
    from prompt2gerber.engines.freerouting.dsn_metrics import rip_nets_from_ses
    from prompt2gerber.engines.freerouting.router import FastRouteRunner
    from prompt2gerber.kicad.pcb_adapter import parse_drc_reroute_nets

    ses_in = tmp_path / "in.ses"
    ses_out = tmp_path / "out.ses"
    ses_in.write_text(
        '(session T\n  (routes\n    (network_out\n'
        '      (net GND (wire (path F.Cu 2000 0 0 10 0)))\n'
        '      (net SPI_MOSI (wire (path F.Cu 2000 0 10 20 10)))\n'
        '      (net "Net-(R1-Pad1)" (wire (path F.Cu 2000 0 20 20 20)))\n'
        '    )\n  )\n)\n',
        encoding="utf-8",
    )
    ripped = rip_nets_from_ses(ses_in, ses_out, {"SPI_MOSI", "Net-(R1-Pad1)"})
    assert ripped == 2
    out_txt = ses_out.read_text(encoding="utf-8")
    assert "(net GND" in out_txt
    assert "SPI_MOSI" not in out_txt
    assert "Net-(R1-Pad1)" not in out_txt

    drc_json = tmp_path / "drc.json"
    drc_json.write_text(
        json.dumps(
            {
                "violations": [
                    {
                        "type": "clearance",
                        "items": [{"description": "Piste [SPI_MOSI] sur F.Cu"}],
                    },
                    {
                        "type": "copper_edge_clearance",
                        "items": [{"description": "Pad 1 [ANT_RF] de J_ANT"}],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    assert parse_drc_reroute_nets(drc_json) == {"SPI_MOSI"}

    runner = FastRouteRunner(tmp_path / "a.dsn", tmp_path / "a.ses", initial_session=ses_out)
    assert any(arg == f"--initial-session={ses_out.resolve()}" for arg in runner.build_command())


def test_pipeline2_targeted_post_drc_reroute_pass(tmp_path: Path) -> None:
    """`run_pipeline2` triggers a targeted `--initial-session` FastRoute pass on residual DRC errors."""
    from prompt2gerber.kicad.pcb_adapter import DrcReport
    from prompt2gerber.pipeline2 import run_pipeline2

    ws, _ = scaffold_project(tmp_path / "ReroutePCB", agent="antigravity")
    pcb_file = ws / "ReroutePCB.kicad_pcb"
    dsn_file = ws / "routing" / "ReroutePCB.dsn"
    pcb_file.write_text("(kicad_pcb)", encoding="utf-8")
    dsn_file.parent.mkdir(parents=True, exist_ok=True)
    dsn_file.write_text("(pcb ReroutePCB)", encoding="utf-8")

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "1k", "0603", 10.0, 10.0, 0.0, 1, False),
            "R2": ComponentGeometry("R2", "1k", "0603", 20.0, 10.0, 0.0, 1, False),
        },
        nets={"SIG_A": [("R1", "1"), ("R2", "1")], "GND": [("R1", "2"), ("R2", "2")]},
    )

    seen_initial_sessions: list[Path | None] = []

    class _RerouteRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, **kwargs: object) -> None:
            self.ses_path = ses_path
            init_s = kwargs.get("initial_session")
            seen_initial_sessions.append(Path(init_s) if isinstance(init_s, Path) else None)

        def run(self) -> dict:
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text(
                '(session ReroutePCB (routes (network_out (net SIG_A (wire (path F.Cu 2000 0 0 10 0))))))',
                encoding="utf-8",
            )
            return {"success": True, "unrouted_items": 0, "violations": 0, "summary": "ok"}

    drc_path = ws / "fab" / "reports" / "drc.json"
    drc_path.parent.mkdir(parents=True, exist_ok=True)
    drc_path.write_text(
        json.dumps({"violations": [{"type": "clearance", "items": [{"description": "Track [SIG_A]"}]}]}),
        encoding="utf-8",
    )
    drc_calls = 0

    def _mock_drc(_pcb: Path, _out: Path) -> DrcReport:
        nonlocal drc_calls
        drc_calls += 1
        if drc_calls == 1:
            return DrcReport(ok=False, violations_count=1, unconnected_count=0, raw_report_path=drc_path)
        return DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=drc_path)

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _RerouteRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=0),
        patch("prompt2gerber.pipeline2.polish_board_dfm", return_value={"teardrops_enabled": 0, "silkscreen_moved": 0}),
        patch("prompt2gerber.pipeline2.run_drc", side_effect=_mock_drc),
        patch("prompt2gerber.pipeline2.export_gerbers_and_previews", return_value=([], [], None)),
        patch("prompt2gerber.pipeline2.export_assembly_and_step", return_value=(None, None, None)),
    ):
        res = run_pipeline2(ws, place_iterations=50, route_passes=2, layout_retries=1)

    assert len(seen_initial_sessions) == 2
    assert seen_initial_sessions[0] is None
    assert seen_initial_sessions[1] is not None
    assert seen_initial_sessions[1].name.endswith(".post_drc_seed.ses")
    assert res.drc.ok is True
    assert res.drc.violations_count == 0


def test_pipeline2_incremental_session_seeding_on_locked_retry(tmp_path: Path) -> None:
    """`run_pipeline2` forwards explicit `initial_session` on attempt 0 and reuses `.retry_seed.ses` when placement is unchanged."""
    from prompt2gerber.engines.placer import PlacementResult
    from prompt2gerber.kicad.pcb_adapter import DrcReport
    from prompt2gerber.pipeline2 import run_pipeline2

    ws, _ = scaffold_project(tmp_path / "SeedRetryPCB", agent="antigravity")
    pcb_file = ws / "SeedRetryPCB.kicad_pcb"
    dsn_file = ws / "routing" / "SeedRetryPCB.dsn"
    pcb_file.write_text("(kicad_pcb)", encoding="utf-8")
    dsn_file.parent.mkdir(parents=True, exist_ok=True)
    dsn_file.write_text("(pcb SeedRetryPCB)", encoding="utf-8")

    explicit_seed = ws / "routing" / "prev.ses"
    explicit_seed.write_text("(session SeedRetryPCB)", encoding="utf-8")

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "1k", "0603", 10.0, 10.0, 0.0, 1, False),
            "R2": ComponentGeometry("R2", "1k", "0603", 20.0, 10.0, 0.0, 1, False),
        },
        nets={"SIG_A": [("R1", "1"), ("R2", "1")]},
    )

    locked_placement = PlacementResult(
        placements={
            "R1": {"x_mm": 10.0, "y_mm": 10.0, "rotation_deg": 0.0, "side": "F.Cu"},
            "R2": {"x_mm": 20.0, "y_mm": 10.0, "rotation_deg": 0.0, "side": "F.Cu"},
        },
        cost=1.0,
        hpwl_mm=10.0,
        overlaps=0,
        out_of_bounds=0,
    )

    seen_initial_sessions: list[Path | None] = []
    call_idx = 0

    class _SeedTrackingRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, **kwargs: object) -> None:
            self.ses_path = ses_path
            init_s = kwargs.get("initial_session")
            seen_initial_sessions.append(Path(init_s) if isinstance(init_s, Path) else None)

        def run(self) -> dict:
            nonlocal call_idx
            call_idx += 1
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session SeedRetryPCB)", encoding="utf-8")
            if call_idx == 1:
                return {"success": False, "unrouted_items": 1, "violations": 0, "summary": "1 unrouted"}
            return {"success": True, "unrouted_items": 0, "violations": 0, "summary": "ok"}

    drc_path = ws / "fab" / "reports" / "drc.json"
    drc_path.parent.mkdir(parents=True, exist_ok=True)
    drc_path.write_text(json.dumps({"violations": []}), encoding="utf-8")

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board", return_value=locked_placement),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _SeedTrackingRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=0),
        patch("prompt2gerber.pipeline2.polish_board_dfm", return_value={"teardrops_enabled": 0, "silkscreen_moved": 0}),
        patch("prompt2gerber.pipeline2.run_drc", return_value=DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=drc_path)),
        patch("prompt2gerber.pipeline2.export_gerbers_and_previews", return_value=([], [], None)),
        patch("prompt2gerber.pipeline2.export_assembly_and_step", return_value=(None, None, None)),
    ):
        run_pipeline2(
            ws,
            place_iterations=50,
            route_passes=2,
            layout_retries=2,
            initial_session=explicit_seed,
        )

    assert len(seen_initial_sessions) == 2
    assert seen_initial_sessions[0] == explicit_seed.resolve()
    assert seen_initial_sessions[1] is not None
    assert seen_initial_sessions[1].name.endswith(".retry_seed.ses")
    assert not (ws / "routing" / "SeedRetryPCB.retry_seed.ses").exists()


def test_pcb_3d_review_skill_and_render_3d_views(tmp_path: Path) -> None:
    """`scaffold_project` installs `pcb-3d-review` skill and `render_3d_views` renders 4 orientations."""
    from prompt2gerber.kicad.pcb_adapter import render_3d_views

    ws, _ = scaffold_project(tmp_path / "Render3D", agent="antigravity")
    skill_md = ws / ".agents" / "skills" / "pcb-3d-review" / "SKILL.md"
    assert skill_md.is_file()
    assert "render_top.png" in skill_md.read_text(encoding="utf-8")
    assert "pcb-3d-review/SKILL.md" in (ws / "AGENTS.md").read_text(encoding="utf-8")

    pcb_file = ws / "Render3D.kicad_pcb"
    pcb_file.write_text("(kicad_pcb)", encoding="utf-8")
    reports_dir = ws / "fab" / "reports"
    seen_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: object) -> object:
        seen_cmds.append(cmd)
        out_idx = cmd.index("--output") + 1
        out_path = Path(cmd[out_idx])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"PNG")
        return type("Proc", (), {"returncode": 0})()

    with (
        patch("prompt2gerber.kicad.pcb_adapter._require_kicad_tools", return_value=(Path("kicad-cli"), Path("python"), Path("kicad"))),
        patch("prompt2gerber.kicad.pcb_adapter.subprocess.run", side_effect=_fake_run),
    ):
        rendered = render_3d_views(pcb_file, reports_dir)

    assert [p.name for p in rendered] == [
        "render_top.png",
        "render_bottom.png",
        "render_iso_front.png",
        "render_iso_back.png",
    ]
    assert len(seen_cmds) == 4
    assert "--rotate" in seen_cmds[2]
    assert "--rotate" in seen_cmds[3]


def test_run_pipeline2_backs_off_margin_on_overlap(tmp_path: Path) -> None:
    """`run_pipeline2` shrinks `routing_margin_mm` and halves `extra_margins_mm` on overlaps."""
    ws, _ = scaffold_project(tmp_path / "BackoffPCB", agent="antigravity")
    pcb_file = ws / "BackoffPCB.kicad_pcb"
    dsn_file = ws / "routing" / "BackoffPCB.dsn"

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-26T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry("R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False),
            "D1": ComponentGeometry("D1", "D1", "LED_0603", 20.0, 10.0, 0.0, 1, False),
        },
        nets={"LED_ANODE": [("R1", "2"), ("D1", "2")]},
    )

    seen_calls: list[tuple[float, dict[str, float] | None]] = []

    def _fake_place_board(*args, **kwargs):
        seen_calls.append(
            (float(kwargs.get("routing_margin_mm", 0.0)), kwargs.get("extra_margins_mm"))
        )
        attempt_idx = len(seen_calls)
        return PlacementResult(
            placements={
                "R1": {"x_mm": 10.0, "y_mm": 10.0, "rotation_deg": 0.0},
                "D1": {"x_mm": 20.0, "y_mm": 10.0, "rotation_deg": 0.0},
            },
            hpwl_mm=10.0,
            overlaps=1 if attempt_idx == 2 else 0,
            out_of_bounds=0,
            oob_free=0,
            oob_anchored=0,
        )

    drc_report = DrcReport(
        ok=True,
        violations_count=0,
        unconnected_count=0,
        raw_report_path=ws / "fab" / "reports" / "drc.json",
    )

    class _Runner:
        calls = 0

        def __init__(self, dsn_path: Path, ses_path: Path, **_kwargs) -> None:
            self.ses_path = ses_path

        def run(self, **_kwargs) -> dict:
            type(self).calls += 1
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session BackoffPCB)", encoding="utf-8")
            if type(self).calls == 1:
                return {
                    "success": False,
                    "unrouted_items": 1,
                    "violations": 0,
                    "summary": "Partial",
                    "diagnosis": {"congestion": 1, "blocked": 0, "ignored": 0},
                    "unrouted_details": [
                        {
                            "net": "LED_ANODE",
                            "from": {"kind": "pin", "component": "R1"},
                            "to": {"kind": "pin", "component": "D1"},
                            "diagnosis": {"class": "congestion"},
                        }
                    ],
                }
            return {
                "success": True,
                "unrouted_items": 0,
                "violations": 0,
                "summary": "100% routed",
                "diagnosis": {"congestion": 0, "blocked": 0, "ignored": 0},
                "unrouted_details": [],
            }

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.place_board", side_effect=_fake_place_board),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _Runner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.compute_stitching_vias", return_value=[]),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=0),
        patch("prompt2gerber.pipeline2.run_drc", return_value=drc_report),
        patch(
            "prompt2gerber.pipeline2.export_gerbers_and_previews",
            return_value=([], [], ws / "fab" / "reports" / "board_preview.svg"),
        ),
        patch(
            "prompt2gerber.pipeline2.export_assembly_and_step",
            return_value=(None, ws / "fab" / "assembly" / "BackoffPCB-bom.csv", None),
        ),
    ):
        res = run_pipeline2(ws, place_iterations=50, route_passes=2, layout_retries=3)

    assert res.routing_metrics["unrouted_items"] == 0
    assert seen_calls == [
        (0.0, None),
        (0.0, {"D1": 0.3, "R1": 0.3}),
        (0.0, {"D1": 0.15, "R1": 0.15}),
    ]
