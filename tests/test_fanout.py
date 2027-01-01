"""Unit tests for deterministic pre-fanout engine and Pipeline 2 integration."""

from __future__ import annotations

import json
import math
from pathlib import Path
from unittest.mock import patch

from prompt2gerber.engines.fanout import (
    compute_pre_fanout,
    snapshot_with_placement,
)
from prompt2gerber.engines.placer import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
)
from prompt2gerber.kicad.pcb_adapter import DrcReport, apply_pre_fanout
from prompt2gerber.pipeline2 import run_pipeline2
from prompt2gerber.scaffolder import scaffold_project
from prompt2gerber.schemas import BoardConstraints


def _base_constraints(layers: int = 2, plane_nets: list[str] | None = None) -> BoardConstraints:
    return BoardConstraints.model_validate(
        {
            "project": "FanoutTest",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": layers},
            "plane_nets": plane_nets if plane_nets is not None else ["GND"],
        }
    )


def test_compute_pre_fanout_qfn_and_skips_tht() -> None:
    """SMD GND pads get stubs+vias, EPAD gets via-in-pad, and THT pads are skipped."""
    qfn_pads = [
        PadGeometry("1", "SIG1", 17.0, 14.0, -3.0, -1.0, 0.35, 0.8),
        PadGeometry("2", "GND", 17.0, 15.0, -3.0, 0.0, 0.35, 0.8),
        PadGeometry("3", "SIG2", 17.0, 16.0, -3.0, 1.0, 0.35, 0.8),
        PadGeometry("4", "GND", 23.0, 15.0, 3.0, 0.0, 0.35, 0.8),
        # Large exposed thermal pad
        PadGeometry("EP", "GND", 20.0, 15.0, 0.0, 0.0, 3.0, 3.0),
    ]
    tht_pads = [
        PadGeometry("1", "GND", 5.0, 15.0, 0.0, 0.0, 1.7, 1.7, drill_mm=1.0),
        PadGeometry("2", "VCC", 7.54, 15.0, 2.54, 0.0, 1.7, 1.7, drill_mm=1.0),
    ]
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-11T00:00:00Z",
        components_count=2,
        pads_count=7,
        nets_count=4,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "U1", "Package_DFN_QFN:QFN-16", 20.0, 15.0, 0.0, 1, False, pads=qfn_pads),
            "J1": ComponentGeometry("J1", "J1", "Connector_PinHeader:PinHeader_1x02", 5.0, 15.0, 0.0, 1, True, pads=tht_pads),
        },
        nets={},
    )

    plan = compute_pre_fanout(snapshot, _base_constraints(layers=2))
    # 2 perimeter GND pads get stubs+vias, 1 EPAD gets via-in-pad (no stub), THT J1 skipped
    assert len(plan.vias) == 3
    assert len(plan.stubs) == 2
    assert plan.skipped_pads == 0
    assert any(math.isclose(v.x_mm, 20.0, abs_tol=1e-3) and math.isclose(v.y_mm, 15.0, abs_tol=1e-3) for v in plan.vias)
    # Perimeter left pad (17, 15) should fan out to the left (< 17)
    left_stub = next(s for s in plan.stubs if math.isclose(s.x1_mm, 17.0, abs_tol=1e-3))
    assert left_stub.x2_mm < 17.0
    # Perimeter right pad (23, 15) should fan out to the right (> 23)
    right_stub = next(s for s in plan.stubs if math.isclose(s.x1_mm, 23.0, abs_tol=1e-3))
    assert right_stub.x2_mm > 23.0


def test_compute_pre_fanout_4layer_multiple_planes() -> None:
    """4-layer boards fan out all declared `plane_nets`; 2-layer boards only fan out primary plane."""
    pads = [
        PadGeometry("1", "GND", 19.0, 15.0, -1.0, 0.0, 0.8, 0.9),
        PadGeometry("2", "3V3", 21.0, 15.0, 1.0, 0.0, 0.8, 0.9),
    ]
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-11T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "C1": ComponentGeometry("C1", "C1", "Capacitor_SMD:C_0603", 20.0, 15.0, 0.0, 1, False, pads=pads),
        },
        nets={},
    )

    plan_2l = compute_pre_fanout(snapshot, _base_constraints(layers=2, plane_nets=["3V3", "GND"]))
    assert {v.net_name for v in plan_2l.vias} == {"3V3"}  # sorted(plane_nets)[0]

    plan_4l = compute_pre_fanout(snapshot, _base_constraints(layers=4, plane_nets=["3V3", "GND"]))
    assert {v.net_name for v in plan_4l.vias} == {"3V3", "GND"}


def test_compute_pre_fanout_respects_keepouts_and_edges() -> None:
    """Fanout avoids keepout zones and board edges."""
    pads = [
        PadGeometry("1", "GND", 1.0, 15.0, -1.0, 0.0, 0.8, 0.9),
        PadGeometry("2", "SIG", 3.0, 15.0, 1.0, 0.0, 0.8, 0.9),
    ]
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-11T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "C1": ComponentGeometry("C1", "C1", "Capacitor_SMD:C_0603", 2.0, 15.0, 0.0, 1, False, pads=pads),
        },
        nets={},
        keepout_rects=[(0.0, 10.0, 1.2, 20.0)],
    )

    plan = compute_pre_fanout(snapshot, _base_constraints(layers=2))
    assert len(plan.vias) == 1
    via = plan.vias[0]
    # Must not fan out left into edge/keepout (x <= 1.2)
    assert via.x_mm >= 0.8
    assert not (0.0 <= via.x_mm <= 1.2 and 10.0 <= via.y_mm <= 20.0)


def test_snapshot_with_placement_rotates_and_flips() -> None:
    """`snapshot_with_placement` transforms pad positions for rotation and bottom-side flip."""
    pad = PadGeometry("1", "GND", 1.0, 0.0, 1.0, 2.0, 0.8, 0.8)
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-11T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={"C1": ComponentGeometry("C1", "C1", "C_0603", 0.0, 0.0, 0.0, 1, False, pads=[pad])},
        nets={},
    )
    updated = snapshot_with_placement(
        snapshot,
        {"C1": {"x_mm": 10.0, "y_mm": 20.0, "rot_deg": 90.0, "side": "bottom"}},
    )
    comp = updated.components["C1"]
    assert comp.layer == 2
    assert math.isclose(comp.pads[0].x_mm, 8.0, abs_tol=1e-4)
    assert math.isclose(comp.pads[0].y_mm, 19.0, abs_tol=1e-4)


def test_apply_pre_fanout_calls_kicad_python(tmp_path: Path) -> None:
    """`apply_pre_fanout` dispatches stubs and vias to `_run_kicad_python`."""
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)", encoding="utf-8")

    assert apply_pre_fanout(pcb, [], [], clear_existing=False) == (0, 0)

    with (
        patch("prompt2gerber.kicad.pcb_adapter._require_kicad_tools", return_value=(Path("cli"), Path("py"), Path("fp"))),
        patch("prompt2gerber.kicad.pcb_adapter._run_kicad_python", return_value={"added_stubs": 1, "added_vias": 1}) as mock_run,
    ):
        res = apply_pre_fanout(
            pcb,
            [{"x1_mm": 10.0, "y1_mm": 10.0, "x2_mm": 10.8, "y2_mm": 10.0, "width_mm": 0.25, "layer": 1, "net_name": "GND"}],
            [{"x_mm": 10.8, "y_mm": 10.0, "net_name": "GND", "drill_mm": 0.3, "diameter_mm": 0.6}],
            clear_existing=True,
        )
    assert res == (1, 1)
    payload = mock_run.call_args.args[2]
    assert payload["clear_existing"] is True
    assert len(payload["stubs"]) == 1
    assert len(payload["vias"]) == 1


def test_run_pipeline2_injects_pre_fanout_before_dsn(tmp_path: Path) -> None:
    """`run_pipeline2` runs `apply_pre_fanout` before `export_dsn` when SMD GND pads exist."""
    ws, _ = scaffold_project(tmp_path / "FanoutPCB", agent="claude")
    pcb_file = ws / "FanoutPCB.kicad_pcb"
    dsn_file = ws / "routing" / "FanoutPCB.dsn"

    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-11T00:00:00Z",
        components_count=2,
        pads_count=4,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry(
                "R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False,
                pads=[
                    PadGeometry("1", "SIG", 9.2, 10.0, -0.8, 0.0, 0.8, 0.9),
                    PadGeometry("2", "GND", 10.8, 10.0, 0.8, 0.0, 0.8, 0.9),
                ],
            ),
            "D1": ComponentGeometry(
                "D1", "D1", "LED_0603", 20.0, 10.0, 0.0, 1, False,
                pads=[
                    PadGeometry("1", "SIG", 19.2, 10.0, -0.8, 0.0, 0.8, 0.9),
                    PadGeometry("2", "GND", 20.8, 10.0, 0.8, 0.0, 0.8, 0.9),
                ],
            ),
        },
        nets={"SIG": [("R1", "1"), ("D1", "1")], "GND": [("R1", "2"), ("D1", "2")]},
    )

    call_order: list[str] = []

    def _spy_fanout(*_args, **_kwargs):
        call_order.append("apply_pre_fanout")
        return (2, 2)

    def _spy_dsn(*_args, **_kwargs):
        call_order.append("export_dsn")
        return dsn_file

    class _FakeRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, **_kwargs) -> None:
            self.ses_path = ses_path

        def run(self) -> dict:
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session FanoutPCB)", encoding="utf-8")
            return {"success": True, "unrouted_items": 0, "violations": 0, "summary": "100% routed"}

    drc_report = DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=ws / "fab" / "reports" / "drc.json")

    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=2),
        patch("prompt2gerber.pipeline2.apply_pre_fanout", side_effect=_spy_fanout),
        patch("prompt2gerber.pipeline2.export_dsn", side_effect=_spy_dsn),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _FakeRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=2),
        patch("prompt2gerber.pipeline2.run_drc", return_value=drc_report),
        patch("prompt2gerber.pipeline2.export_gerbers_and_previews", return_value=([], [], None)),
        patch("prompt2gerber.pipeline2.export_assembly_and_step", return_value=(None, None, None)),
    ):
        res = run_pipeline2(ws, place_iterations=200, route_passes=2)

    assert res.drc.ok is True
    assert call_order == ["apply_pre_fanout", "export_dsn"]


def test_run_pipeline2_keeps_gnd_active_when_fanout_skips_pads(tmp_path: Path) -> None:
    """`run_pipeline2` does not pass `ignore_net_classes` when `skipped_pads > 0`."""
    from prompt2gerber.engines.fanout import PreFanoutPlan

    ws, _ = scaffold_project(tmp_path / "SkipGndPCB", agent="antigravity")
    constraints = json.loads((ws / "constraints.json").read_text(encoding="utf-8"))
    constraints["board"]["layers"] = 4
    (ws / "constraints.json").write_text(json.dumps(constraints), encoding="utf-8")

    pcb_file = ws / "SkipGndPCB.kicad_pcb"
    dsn_file = ws / "routing" / "SkipGndPCB.dsn"
    fake_snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-12T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry(
                "R1", "R1", "R_0603", 10.0, 10.0, 0.0, 1, False,
                pads=[PadGeometry("1", "GND", 10.0, 10.0, 0.0, 0.0, 0.8, 0.9)],
            ),
        },
        nets={"GND": [("R1", "1")]},
    )

    seen_ignore: list[list[str]] = []

    class _SpyRunner:
        def __init__(self, dsn_path: Path, ses_path: Path, **kwargs) -> None:
            self.ses_path = ses_path
            seen_ignore.append(list(kwargs.get("ignore_net_classes") or []))

        def run(self) -> dict:
            self.ses_path.parent.mkdir(parents=True, exist_ok=True)
            self.ses_path.write_text("(session SkipGndPCB)", encoding="utf-8")
            return {"success": True, "unrouted_items": 0, "violations": 0, "summary": "100% routed"}

    drc_report = DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=ws / "fab" / "reports" / "drc.json")
    with (
        patch("prompt2gerber.pipeline2.build_pcb_from_netlist", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.extract_board_geometry", return_value=fake_snapshot),
        patch("prompt2gerber.pipeline2.apply_placement", return_value=1),
        patch("prompt2gerber.pipeline2.compute_pre_fanout", return_value=PreFanoutPlan(stubs=[], vias=[], skipped_pads=2)),
        patch("prompt2gerber.pipeline2.export_dsn", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.patch_dsn_file", return_value=dsn_file),
        patch("prompt2gerber.pipeline2.resolve_ignored_gnd_dsn_classes", return_value=["kicad_default_GND"]),
        patch("prompt2gerber.pipeline2.FastRouteRunner", _SpyRunner),
        patch("prompt2gerber.pipeline2.import_ses", return_value=pcb_file),
        patch("prompt2gerber.pipeline2.add_stitching_vias", return_value=0),
        patch("prompt2gerber.pipeline2.run_drc", return_value=drc_report),
        patch("prompt2gerber.pipeline2.export_gerbers_and_previews", return_value=([], [], None)),
        patch("prompt2gerber.pipeline2.export_assembly_and_step", return_value=(None, None, None)),
    ):
        run_pipeline2(ws, place_iterations=100, route_passes=2)

    assert seen_ignore == [[]]


def test_compute_pre_fanout_avoids_existing_vias_and_crossing_stubs() -> None:
    """Fanout stubs must never cross existing vias or stubs from another plane net (BgaRfBenchmark)."""
    from prompt2gerber.engines.fanout import _point_to_seg_dist, _seg_to_seg_dist

    pads = [
        PadGeometry("P5", "GND", 19.95, 23.97, -0.05, 0.0, 0.22, 0.22),
        PadGeometry("N5", "VCC_3V3", 19.95, 24.47, -0.05, 0.5, 0.22, 0.22),
        PadGeometry("P6", "GND", 19.45, 23.97, -0.55, 0.0, 0.22, 0.22),
    ]
    # Place an existing VCC_3V3 via directly east of P5 along the old colliding stub path.
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=1,
        pads_count=3,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 40.0},
        components={
            "U_FPGA": ComponentGeometry(
                "U_FPGA", "U_FPGA", "BGA", 17.7, 26.22, 180.0, 1, False, pads=pads
            ),
        },
        nets={},
        routed_vias=[(20.4242, 23.9958, 0.35, "VCC_3V3")],
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "BgaStubClear",
            "version": "0.1.0",
            "fabricator_profile": "jlcpcb-hdi",
            "board": {"width_mm": 40.0, "height_mm": 40.0, "layers": 4},
            "plane_nets": ["GND", "VCC_3V3"],
        }
    )

    plan = compute_pre_fanout(snapshot, constraints)
    for stub in plan.stubs:
        # Stub must stay clear of the pre-existing VCC_3V3 via.
        d_via = _point_to_seg_dist(20.4242, 23.9958, stub.x1_mm, stub.y1_mm, stub.x2_mm, stub.y2_mm)
        assert d_via >= (0.35 / 2.0 + stub.width_mm / 2.0 + 0.09 - 1e-4)
    # No two stubs from different nets may cross or violate clearance.
    for i, sa in enumerate(plan.stubs):
        for sb in plan.stubs[i + 1 :]:
            if sa.net_name == sb.net_name:
                continue
            d_seg = _seg_to_seg_dist(
                sa.x1_mm, sa.y1_mm, sa.x2_mm, sa.y2_mm, sb.x1_mm, sb.y1_mm, sb.x2_mm, sb.y2_mm
            )
            assert d_seg >= (sa.width_mm / 2.0 + sb.width_mm / 2.0 + 0.09 - 1e-4)


def test_compute_pre_fanout_adds_direct_decoupling_stub() -> None:
    """`compute_pre_fanout` adds a direct short stub from a nearby decoupling cap pad to its IC rail pad."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=2,
        pads_count=6,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 30.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry(
                "U1", "U1", "QFN", 10.0, 15.0, 0.0, 1, False,
                pads=[
                    PadGeometry("1", "VCC_3V3", 12.0, 15.0, 2.0, 0.0, 0.4, 0.4),
                    PadGeometry("2", "GND", 8.0, 15.0, -2.0, 0.0, 0.4, 0.4),
                    PadGeometry("3", "SIG_A", 10.0, 17.0, 0.0, 2.0, 0.4, 0.4),
                    PadGeometry("4", "SIG_B", 10.0, 13.0, 0.0, -2.0, 0.4, 0.4),
                ],
            ),
            "C1": ComponentGeometry(
                "C1", "100nF", "0402", 14.2, 15.0, 0.0, 1, False,
                pads=[
                    PadGeometry("1", "VCC_3V3", 13.7, 15.0, -0.5, 0.0, 0.5, 0.5),
                    PadGeometry("2", "GND", 14.7, 15.0, 0.5, 0.0, 0.5, 0.5),
                ],
            ),
        },
        nets={
            "VCC_3V3": [("U1", "1"), ("C1", "1")],
            "GND": [("U1", "2"), ("C1", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "DecStub",
            "version": "0.1.0",
            "fabricator_profile": "jlcpcb",
            "board": {"width_mm": 30.0, "height_mm": 30.0, "layers": 4},
            "plane_nets": ["GND"],
        }
    )

    plan = compute_pre_fanout(snapshot, constraints)
    vcc_stubs = [s for s in plan.stubs if s.net_name == "VCC_3V3"]
    assert len(vcc_stubs) == 1
    assert (vcc_stubs[0].x1_mm, vcc_stubs[0].y1_mm) == (13.7, 15.0)
    assert (vcc_stubs[0].x2_mm, vcc_stubs[0].y2_mm) == (12.0, 15.0)


def test_compute_pre_fanout_bridges_adjacent_gnd_pads() -> None:
    """`compute_pre_fanout` adds a direct bridge stub between adjacent same-net SMD GND pads."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=1,
        pads_count=2,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 30.0, "height_mm": 30.0},
        components={
            "U4": ComponentGeometry(
                "U4", "U4", "SOT23", 10.0, 15.0, 0.0, 1, False,
                pads=[
                    PadGeometry("1", "GND", 10.0, 15.0, 0.0, 0.0, 0.4, 0.4),
                    PadGeometry("2", "GND", 10.8, 15.0, 0.8, 0.0, 0.4, 0.4),
                ],
            ),
        },
        nets={"GND": [("U4", "1"), ("U4", "2")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "AdjGnd",
            "version": "0.1.0",
            "fabricator_profile": "jlcpcb",
            "board": {"width_mm": 30.0, "height_mm": 30.0, "layers": 4},
            "plane_nets": ["GND"],
        }
    )

    plan = compute_pre_fanout(snapshot, constraints)
    assert any(
        s.net_name == "GND"
        and (s.x1_mm, s.y1_mm) == (10.0, 15.0)
        and (s.x2_mm, s.y2_mm) == (10.8, 15.0)
        for s in plan.stubs
    )


def test_compute_pre_fanout_bga_05mm_hdi_diagonal_dogbone() -> None:
    """0.5 mm pitch BGA on `jlcpcb-hdi` uses 0.25 mm vias, 0.09 mm stubs, and 4-ball diagonal dog-bones."""
    # 4x4 0.5 mm pitch BGA grid (16 circular 0.22 mm pads) around (20.0, 20.0)
    pads: list[PadGeometry] = []
    idx = 0
    for r in range(4):
        for c in range(4):
            idx += 1
            dx = (c - 1.5) * 0.5
            dy = (r - 1.5) * 0.5
            # Put GND on row-1/row-2 balls and a signal on row-2 ball (r=1, c=1 -> "B2")
            net = "GND" if (r, c) in {(0, 1), (1, 2), (2, 1)} else f"SIG_{idx}"
            pads.append(
                PadGeometry(
                    number=f"P{r}_{c}",
                    net=net,
                    x_mm=20.0 + dx,
                    y_mm=20.0 + dy,
                    dx_0_mm=dx,
                    dy_0_mm=dy,
                    width_mm=0.22,
                    height_mm=0.22,
                    shape="CIRCLE",
                )
            )
    snapshot = BoardGeometrySnapshot(
        extracted_at="2027-01-01T00:00:00Z",
        components_count=1,
        pads_count=len(pads),
        nets_count=len(pads),
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 40.0},
        components={
            "U2": ComponentGeometry(
                "U2",
                "U2",
                "Custom_MixedSignal:csfBGA285_10x10mm_P0.5mm",
                20.0,
                20.0,
                0.0,
                1,
                False,
                pads=pads,
            )
        },
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "BgaHdiTest",
            "version": "0.1.0",
            "fabricator_profile": "jlcpcb-hdi",
            "board": {"width_mm": 40.0, "height_mm": 40.0, "layers": 6},
            "plane_nets": ["GND"],
            "net_classes": {"default": {"track_width_mm": 0.12, "clearance_mm": 0.09}},
        }
    )

    plan = compute_pre_fanout(snapshot, constraints)
    assert plan.skipped_pads == 0
    assert len(plan.vias) == 3
    for via in plan.vias:
        assert via.drill_mm == 0.15
        assert via.diameter_mm == 0.25
    # Verify dog-bone stubs use HDI 0.09 mm neck-down width and land on 45-degree quadrant centers (±0.25, ±0.25)
    gnd_stubs = [s for s in plan.stubs if s.net_name == "GND"]
    assert len(gnd_stubs) >= 3
    for stub in gnd_stubs[:3]:
        assert stub.width_mm == 0.09
        assert abs(abs(stub.x2_mm - stub.x1_mm) - 0.25) < 1e-3
        assert abs(abs(stub.y2_mm - stub.y1_mm) - 0.25) < 1e-3


def test_select_congestion_rip_nets_targets_local_neighbors() -> None:
    """`select_congestion_rip_nets` picks the unrouted net plus nearby non-plane neighbors only."""
    from prompt2gerber.pipeline2_helpers import select_congestion_rip_nets

    snapshot = BoardGeometrySnapshot(
        extracted_at="2027-01-01T00:00:00Z",
        components_count=2,
        pads_count=7,
        nets_count=5,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 50.0},
        components={
            "U1": ComponentGeometry(
                "U1",
                "U1",
                "Package_QFP:TQFP-144",
                20.0,
                20.0,
                0.0,
                1,
                False,
                pads=[
                    PadGeometry("92", "FIFO_D19", 20.0, 20.0, 0.0, 0.0, 0.25, 0.8),
                    PadGeometry("93", "FIFO_D20", 20.0, 20.5, 0.0, 0.5, 0.25, 0.8),
                    PadGeometry("94", "FIFO_D21", 20.0, 21.0, 0.0, 1.0, 0.25, 0.8),
                    PadGeometry("95", "GND", 20.0, 21.5, 0.0, 1.5, 0.25, 0.8),
                    PadGeometry("10", "FAR_SIG", 20.0, 35.0, 0.0, 15.0, 0.25, 0.8),
                ],
            ),
            "U3": ComponentGeometry(
                "U3",
                "U3",
                "Package_DFN_QFN:QFN-76",
                35.0,
                20.0,
                0.0,
                1,
                False,
                pads=[
                    PadGeometry("63", "FIFO_D19", 35.0, 20.0, 0.0, 0.0, 0.25, 0.8),
                    PadGeometry("64", "FIFO_D20", 35.0, 20.5, 0.0, 0.5, 0.25, 0.8),
                ],
            ),
        },
        nets={
            "FIFO_D19": [("U1", "92"), ("U3", "63")],
            "FIFO_D20": [("U1", "93"), ("U3", "64")],
            "FIFO_D21": [("U1", "94")],
            "GND": [("U1", "95")],
            "FAR_SIG": [("U1", "10")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "LogicAnalyzer16",
            "version": "0.1.0",
            "board": {"width_mm": 60.0, "height_mm": 50.0, "layers": 6},
            "plane_nets": ["GND"],
        }
    )
    routing_metrics = {
        "diagnosis": {"congestion": 1, "blocked": 0, "ignored": 0},
        "unrouted_details": [
            {
                "net": "FIFO_D20",
                "from": {"kind": "pin", "component": "U1", "pin": "93"},
                "to": {"kind": "pin", "component": "U3", "pin": "64"},
                "diagnosis": {"class": "congestion"},
            }
        ],
    }

    rip_nets = select_congestion_rip_nets(routing_metrics, snapshot, constraints)
    assert rip_nets == {"FIFO_D20", "FIFO_D19", "FIFO_D21"}

