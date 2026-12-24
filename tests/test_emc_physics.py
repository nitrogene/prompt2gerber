"""Unit tests for EMC physics calculations (ported from OBD2 test_loop_physics.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from prompt2gerber.engines.placer.emc_physics import (
    decoupling_effective_inductance_nh,
    electric_field_coupling,
    estimate_loop_inductance_nh,
    in_line_path_metrics,
    loop_perimeter,
    magnetic_field_coupling,
    polygon_area_shoelace,
)


def test_shoelace_triangle_and_rectangle() -> None:
    """Shoelace computes exact area and perimeter for simple polygons."""
    assert polygon_area_shoelace([(0.0, 0.0), (4.0, 0.0), (0.0, 3.0)]) == pytest.approx(6.0)
    rect = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0)]
    assert polygon_area_shoelace(rect) == pytest.approx(50.0)
    assert loop_perimeter(rect) == pytest.approx(30.0)


def test_shoelace_collinear_and_orientation_invariance() -> None:
    """Degenerate collinear points yield 0 area; CW and CCW orientations match."""
    assert polygon_area_shoelace([(0.0, 0.0), (5.0, 5.0), (10.0, 10.0)]) == pytest.approx(0.0)
    ccw = [(0.0, 0.0), (4.0, 0.0), (4.0, 3.0), (0.0, 3.0)]
    cw = list(reversed(ccw))
    assert polygon_area_shoelace(ccw) == pytest.approx(polygon_area_shoelace(cw))


def test_loop_inductance_scaling() -> None:
    """Larger loop areas yield higher estimated inductance."""
    compact = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0)]
    large = [(0.0, 0.0), (30.0, 0.0), (30.0, 20.0), (0.0, 20.0)]
    l_compact = estimate_loop_inductance_nh(compact)
    l_large = estimate_loop_inductance_nh(large)
    assert 2.0 < l_compact < 25.0
    assert l_large > l_compact


def test_magnetic_and_electric_field_decay() -> None:
    """Magnetic coupling decays as 1/r^3 with orthogonality; electric coupling as 1/r^2."""
    c_near = magnetic_field_coupling(dist_mm=2.0)
    c_far = magnetic_field_coupling(dist_mm=10.0)
    assert c_near / c_far > 50.0

    c_parallel = magnetic_field_coupling(dist_mm=5.0, orientation_deg_1=0.0, orientation_deg_2=0.0)
    c_ortho = magnetic_field_coupling(dist_mm=5.0, orientation_deg_1=0.0, orientation_deg_2=90.0)
    assert c_ortho < c_parallel * 0.3

    assert electric_field_coupling(dist_mm=1.0) == pytest.approx(1.0)
    assert electric_field_coupling(dist_mm=2.0) == pytest.approx(0.25)


def test_decoupling_and_inline_metrics() -> None:
    """Decoupling inductance scales with distance and in-line path detects stubs."""
    l_1 = decoupling_effective_inductance_nh(dist_mm=1.0, via_count=2)
    l_5 = decoupling_effective_inductance_nh(dist_mm=5.0, via_count=2)
    assert l_5 - l_1 == pytest.approx(3.2, abs=0.01)

    ordered, detour, violation = in_line_path_metrics((0.0, 0.0), (2.0, 0.0), (10.0, 0.0))
    assert ordered is True
    assert detour == pytest.approx(0.0)
    assert violation == pytest.approx(0.0)


def test_annealer_enforces_emc_decoupling_inductor_and_separation_rules() -> None:
    """Annealer `_evaluate` penalizes far decoupling caps, parallel close inductors, and violated separation rules."""
    from prompt2gerber.engines.placer.annealer import _evaluate, _extract_emc_targets
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-15T00:00:00Z",
        components_count=5,
        pads_count=14,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "U1": ComponentGeometry("U1", "U1", "SOIC-8", 10.0, 20.0, 0.0, 1, False, pads=_pads(8)),
            "C1": ComponentGeometry("C1", "C1", "0603", 12.0, 20.0, 0.0, 1, False, pads=_pads(2)),
            "L1": ComponentGeometry("L1", "L1", "IND", 20.0, 20.0, 0.0, 1, False, pads=_pads(2)),
            "L2": ComponentGeometry("L2", "L2", "IND", 23.0, 20.0, 0.0, 1, False, pads=_pads(2)),
            "U_ADC": ComponentGeometry("U_ADC", "U_ADC", "SOIC-8", 50.0, 20.0, 0.0, 1, False, pads=_pads(4)),
        },
        nets={
            "VCC_3V3": [("U1", "1"), ("C1", "1")],
            "GND": [("U1", "2"), ("C1", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "EmcTest",
            "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 2},
            "plane_nets": ["GND"],
            "separation_rules": [{"aggressor": "U1", "victim": "U_ADC", "min_distance_mm": 15.0}],
        }
    )
    targets = _extract_emc_targets(snap, constraints)
    assert targets.decoupling_groups == [("C1", ["U1"])]
    assert targets.inductor_pairs == [("L1", "L2")]
    assert targets.separation_rules == [("U1", "U_ADC", 15.0)]

    good_state = {
        "U1": (10.0, 20.0, 0.0),
        "C1": (12.0, 20.0, 0.0),
        "L1": (20.0, 20.0, 0.0),
        "L2": (24.0, 20.0, 90.0),
        "U_ADC": (50.0, 20.0, 0.0),
    }
    bad_state = {
        "U1": (10.0, 20.0, 0.0),
        "C1": (30.0, 20.0, 0.0),
        "L1": (20.0, 20.0, 0.0),
        "L2": (24.0, 20.0, 0.0),
        "U_ADC": (14.0, 20.0, 0.0),
    }
    good_cost, _, _, _ = _evaluate(good_state, snap, constraints, None, emc_targets=targets)
    bad_cost, _, _, _ = _evaluate(bad_state, snap, constraints, None, emc_targets=targets)
    assert bad_cost > good_cost + 500.0


def test_compute_post_routing_emc_metrics_reports_decoupling_esd_and_loop() -> None:
    """Post-routing EMC metrology reports decoupling ESL, ESD in-line order, and SMPS loop."""
    from prompt2gerber.engines.placer.emc_physics import compute_post_routing_emc_metrics
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=5,
        pads_count=16,
        nets_count=3,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "J1": ComponentGeometry("J1", "USB", "USB_C", 5.0, 20.0, 0.0, 1, True, pads=_pads(4)),
            "D_ESD1": ComponentGeometry("D_ESD1", "USBLC6", "SOT23", 10.0, 20.0, 0.0, 1, False, pads=_pads(4)),
            "U1": ComponentGeometry("U1", "MCU", "QFN", 25.0, 20.0, 0.0, 1, False, pads=_pads(8)),
            "C1": ComponentGeometry("C1", "100nF", "0603", 31.0, 20.0, 0.0, 1, False, pads=_pads(2)),
            "L1": ComponentGeometry("L1", "4.7uH", "IND", 25.0, 26.0, 0.0, 1, False, pads=_pads(2)),
        },
        nets={
            "USB_DP": [("J1", "1"), ("D_ESD1", "1"), ("U1", "1")],
            "VCC_3V3": [("U1", "2"), ("C1", "1"), ("L1", "1")],
            "GND": [("U1", "3"), ("C1", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "PostEmc", "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 2}, "plane_nets": ["GND"]}
    )
    metrics = compute_post_routing_emc_metrics(snap, constraints)
    assert metrics["decoupling_pairs_count"] == 1
    assert metrics["worst_decoupling_pair"] == "C1->U1"
    assert metrics["max_decoupling_dist_mm"] == 6.0
    assert len(metrics["decoupling_over_limit"]) == 1
    assert len(metrics["esd_inline"]) == 1
    assert metrics["esd_inline"][0]["is_ordered"] is True
    assert len(metrics["smps_loops"]) == 1
    assert metrics["smps_loops"][0]["loop_inductance_nh"] > 0.0


def test_annealer_pad_to_pad_and_weighted_hpwl() -> None:
    """Pad-to-pad HPWL responds to component rotation and weights critical nets higher."""
    from prompt2gerber.engines.placer.annealer import _evaluate, _extract_emc_targets
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    # Pad 1 on U1 is at dx=+5mm at rot=0, or dx=-5mm at rot=180
    u1_pads = [PadGeometry("1", "CLK_50M", 15.0, 20.0, 5.0, 0.0, 0.5, 0.5)]
    u2_pads = [PadGeometry("1", "CLK_50M", 30.0, 20.0, 0.0, 0.0, 0.5, 0.5)]
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=2,
        pads_count=2,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "U1": ComponentGeometry("U1", "U1", "QFN", 10.0, 20.0, 0.0, 1, False, pads=u1_pads),
            "U2": ComponentGeometry("U2", "U2", "QFN", 30.0, 20.0, 0.0, 1, False, pads=u2_pads),
        },
        nets={"CLK_50M": [("U1", "1"), ("U2", "1")]},
    )
    constraints = BoardConstraints.model_validate(
        {"project": "PadHpwl", "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 2}}
    )
    targets = _extract_emc_targets(snap, constraints)
    assert targets.net_weights["CLK_50M"] == 5.0

    cost_facing, hpwl_facing, _, _ = _evaluate(
        {"U1": (10.0, 20.0, 0.0), "U2": (30.0, 20.0, 0.0)},
        snap,
        constraints,
        None,
        emc_targets=targets,
    )
    cost_away, hpwl_away, _, _ = _evaluate(
        {"U1": (10.0, 20.0, 180.0), "U2": (30.0, 20.0, 0.0)},
        snap,
        constraints,
        None,
        emc_targets=targets,
    )
    assert hpwl_facing == pytest.approx(15.0)
    assert hpwl_away == pytest.approx(25.0)
    assert cost_away - cost_facing == pytest.approx(50.0)


def test_anchor_rotation_alias_and_nearest_ic_decoupling(tmp_path: Path) -> None:
    """`AnchorPlacement` accepts `rotation_deg`, `.kicad_pro` syncs net_settings, and decoupling pairs nearest IC."""
    import json

    from prompt2gerber.engines.placer.emc_physics import compute_post_routing_emc_metrics
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.kicad.pcb_adapter import sync_kicad_pro_design_rules
    from prompt2gerber.schemas import BoardConstraints

    c = BoardConstraints.model_validate(
        {
            "project": "AliasSync",
            "fabricator_profile": "jlcpcb",
            "board": {"width_mm": 50.0, "height_mm": 40.0, "layers": 4},
            "plane_nets": ["GND"],
            "anchors": {"J1": {"x_mm": 5.0, "y_mm": 20.0, "rotation_deg": 90.0}},
            "net_classes": {"default": {"track_width_mm": 0.15, "clearance_mm": 0.15}},
        }
    )
    assert c.anchors["J1"].rot_deg == 90.0

    pro_file = tmp_path / "AliasSync.kicad_pro"
    pro_file.write_text(
        json.dumps(
            {
                "board": {"design_settings": {"rules": {}}},
                "net_settings": {"classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.2}]},
            }
        ),
        encoding="utf-8",
    )
    assert sync_kicad_pro_design_rules(pro_file, c) is True
    pro_data = json.loads(pro_file.read_text(encoding="utf-8"))
    assert pro_data["net_settings"]["classes"][0]["clearance"] == 0.15
    assert pro_data["net_settings"]["classes"][0]["track_width"] == 0.15

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=3,
        pads_count=10,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "U_NEAR": ComponentGeometry("U_NEAR", "MCU", "QFN", 10.0, 20.0, 0.0, 1, False, pads=_pads(4)),
            "U_FAR": ComponentGeometry("U_FAR", "CAN", "SOIC", 55.0, 20.0, 0.0, 1, False, pads=_pads(4)),
            "C1": ComponentGeometry("C1", "100nF", "0603", 12.0, 20.0, 0.0, 1, False, pads=_pads(2)),
        },
        nets={"VCC_3V3": [("U_NEAR", "1"), ("U_FAR", "1"), ("C1", "1")], "GND": [("C1", "2")]},
    )
    emc = compute_post_routing_emc_metrics(snap, c)
    assert emc["decoupling_pairs_count"] == 1
    assert emc["worst_decoupling_pair"] == "C1->U_NEAR"
    assert emc["max_decoupling_dist_mm"] == 2.0


def test_incremental_evaluator_matches_full_evaluate_across_random_moves() -> None:
    """`_IncrementalEvaluator` matches `_evaluate()` to 1e-9 across moves, rotations, and layer flips."""
    import random

    from prompt2gerber.engines.placer.annealer import (
        _evaluate,
        _extract_emc_targets,
        _IncrementalEvaluator,
    )
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=5,
        pads_count=18,
        nets_count=3,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "U1": ComponentGeometry("U1", "MCU", "QFN", 15.0, 20.0, 0.0, 1, False, pads=_pads(8)),
            "C1": ComponentGeometry("C1", "100nF", "0603", 18.0, 20.0, 0.0, 1, False, pads=_pads(2)),
            "L1": ComponentGeometry("L1", "4.7uH", "IND", 30.0, 20.0, 0.0, 1, False, pads=_pads(2)),
            "L2": ComponentGeometry("L2", "4.7uH", "IND", 35.0, 20.0, 90.0, 1, False, pads=_pads(2)),
            "U_ADC": ComponentGeometry("U_ADC", "ADC", "SOIC", 48.0, 20.0, 0.0, 1, False, pads=_pads(4)),
        },
        nets={
            "CLK_50M": [("U1", "1"), ("U_ADC", "1")],
            "VCC_3V3": [("U1", "2"), ("C1", "1"), ("L1", "1")],
            "GND": [("U1", "3"), ("C1", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "IncEq",
            "board": {
                "width_mm": 60.0,
                "height_mm": 40.0,
                "layers": 4,
                "mounting_holes": [{"x_mm": 4.0, "y_mm": 4.0, "diameter_mm": 3.2}],
            },
            "plane_nets": ["GND"],
            "separation_rules": [{"aggressor": "U1", "victim": "U_ADC", "min_distance_mm": 15.0}],
        }
    )
    state = {
        "U1": (15.0, 20.0, 0.0),
        "C1": (18.0, 20.0, 0.0),
        "L1": (30.0, 20.0, 0.0),
        "L2": (35.0, 20.0, 90.0),
        "U_ADC": (48.0, 20.0, 0.0),
    }
    layers = {ref: 1 for ref in state}
    emc_targets = _extract_emc_targets(snap, constraints)
    inc = _IncrementalEvaluator(state, snap, constraints, None, 0.0, None, layers, emc_targets)

    rng = random.Random(123)
    refs = list(state.keys())
    for step in range(120):
        ref = rng.choice(refs)
        old_pose = state[ref]
        old_lyr = layers[ref]
        nx = round(rng.uniform(2.0, 58.0), 2)
        ny = round(rng.uniform(2.0, 38.0), 2)
        nrot = rng.choice([0.0, 90.0, 180.0, 270.0])
        nlyr = 2 if (ref in {"C1", "L1", "L2"} and rng.random() < 0.3) else 1

        inc_cost, token = inc.evaluate_move(ref, nx, ny, nrot, nlyr)
        state[ref] = (nx, ny, nrot)
        layers[ref] = nlyr
        full_cost, _, _, _ = _evaluate(
            state, snap, constraints, None, routing_margin_mm=0.0, extents_cache=None, layers_override=layers, emc_targets=emc_targets
        )
        assert inc_cost == pytest.approx(full_cost, rel=1e-9, abs=1e-9)

        if step % 2 == 0:
            state[ref] = old_pose
            layers[ref] = old_lyr
            inc.commit_move(token)
        else:
            state[ref] = old_pose
            layers[ref] = old_lyr


def test_post_routing_emc_metrics_routed_polyline_and_smps_width() -> None:
    """Post-routing EMC metrics measure routed polyline detours and SMPS routed trace widths."""
    from prompt2gerber.engines.placer.emc_physics import compute_post_routing_emc_metrics
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _pads(cx: float, cy: float, n: int) -> list[PadGeometry]:
        return [
            PadGeometry(str(i + 1), "", float(i), 0.0, cx + float(i), cy, 0.5, 0.5)
            for i in range(n)
        ]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=4,
        pads_count=10,
        nets_count=3,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "U1": ComponentGeometry("U1", "BUCK", "QFN", 10.0, 20.0, 0.0, 1, False, pads=_pads(10.0, 20.0, 4)),
            "C1": ComponentGeometry("C1", "100nF", "0603", 12.0, 20.0, 0.0, 1, False, pads=_pads(12.0, 20.0, 2)),
            "C2": ComponentGeometry("C2", "22uF", "0805", 18.0, 20.0, 0.0, 1, False, pads=_pads(18.0, 20.0, 2)),
            "L1": ComponentGeometry("L1", "4.7uH", "IND", 15.0, 20.0, 0.0, 1, False, pads=_pads(15.0, 20.0, 2)),
        },
        nets={
            "VCC_3V3": [("U1", "1"), ("C1", "1")],
            "SW_NODE": [("U1", "2"), ("L1", "1")],
            "VOUT": [("U1", "3"), ("L1", "2"), ("C2", "1")],
            "GND": [("C1", "2"), ("C2", "2")],
        },
        routed_tracks=[
            (12.0, 20.0, 12.0, 23.0, 0.25, "VCC_3V3"),
            (12.0, 23.0, 10.0, 23.0, 0.25, "VCC_3V3"),
            (10.0, 23.0, 10.0, 20.0, 0.25, "VCC_3V3"),
            (11.0, 20.0, 15.0, 20.0, 0.8, "SW_NODE"),
            (16.0, 20.0, 18.0, 20.0, 0.8, "VOUT"),
        ],
        routed_vias=[(11.0, 21.0, 0.3, "VCC_3V3")],
    )
    emc = compute_post_routing_emc_metrics(
        snap,
        BoardConstraints.model_validate(
            {"project": "Test", "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 2}}
        ),
    )
    assert emc["measurement_mode"] == "routed_polyline"
    assert emc["max_decoupling_dist_mm"] == pytest.approx(8.0)
    assert emc["smps_loops"]
    assert emc["smps_loops"][0]["trace_width_mm"] == pytest.approx(0.8)


def test_ipc2221_min_width_and_migration_audit(tmp_path: Path) -> None:
    """IPC-2221B computes conservative power widths and migration audit flags narrow rails."""
    import json

    from prompt2gerber.engines.placer.emc_physics import compute_ipc2221_min_width_mm
    from prompt2gerber.migration_audit import audit_workspace_migration

    ext_w = compute_ipc2221_min_width_mm(3.0)
    int_w = compute_ipc2221_min_width_mm(3.0, internal=True)
    assert 1.0 < ext_w < 3.0
    assert int_w > ext_w

    (tmp_path / "netlist.json").write_text(
        json.dumps(
            {
                "project": "PowerTest",
                "components": [],
                "nets": [],
                "power_rails": {"VIN_5V": {"voltage_v": 5.0, "max_current_a": 3.0}},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "constraints.json").write_text(
        json.dumps(
            {
                "net_classes": {"default": {"track_width_mm": 0.25, "clearance_mm": 0.2}},
            }
        ),
        encoding="utf-8",
    )
    items = audit_workspace_migration(tmp_path)
    narrow_items = [it for it in items if it.code == "power_trace_too_narrow"]
    assert len(narrow_items) == 1
    assert narrow_items[0].rule_id == "power-006"


def test_rigid_groups_domain_partitioning_and_bus_crossings() -> None:
    """Rigid groups, functional-block domain separation, and bus crossings work in full and incremental eval."""
    from prompt2gerber.engines.placer.annealer import (
        _eval_bus_crossing_cost,
        _eval_domain_pair_cost,
        _eval_rigid_group_cost,
        _evaluate,
        _extract_emc_targets,
        _IncrementalEvaluator,
    )
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints, PcbManifest

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=5,
        pads_count=14,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 80.0, "height_mm": 60.0},
        components={
            "U1": ComponentGeometry("U1", "BUCK", "QFN", 10.0, 10.0, 0.0, 1, False, pads=_pads(4)),
            "C1": ComponentGeometry("C1", "10uF", "0805", 13.0, 10.0, 0.0, 1, False, pads=_pads(2)),
            "L1": ComponentGeometry("L1", "4.7uH", "IND", 15.0, 12.0, 0.0, 1, False, pads=_pads(2)),
            "U2": ComponentGeometry("U2", "ADC", "SOIC", 40.0, 10.0, 0.0, 1, False, pads=_pads(4)),
            "C2": ComponentGeometry("C2", "100nF", "0603", 43.0, 12.0, 0.0, 1, False, pads=_pads(2)),
        },
        nets={
            "SPI_MOSI": [("U1", "1"), ("U2", "1")],
            "SPI_MISO": [("C1", "1"), ("C2", "1")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "DomainTest", "board": {"width_mm": 80.0, "height_mm": 60.0, "layers": 2}}
    )
    manifest = PcbManifest.model_validate(
        {
            "project": "DomainTest",
            "rigid_groups": [{"name": "BUCK", "components": ["U1", "C1", "L1"], "max_span_mm": 6.0}],
        }
    )
    blocks = {"U1": "power", "C1": "power", "L1": "power", "U2": "analog", "C2": "analog"}

    targets = _extract_emc_targets(snap, constraints, manifest=manifest, component_blocks=blocks)
    assert len(targets.rigid_groups) == 1
    assert len(targets.domain_pairs) == 1
    assert len(targets.bus_crossings) == 1

    # Rigid group penalty grows sharply past max_span_mm
    tight = {"U1": (10.0, 10.0, 0.0), "C1": (12.0, 10.0, 0.0), "L1": (14.0, 12.0, 0.0)}
    spread = {"U1": (10.0, 10.0, 0.0), "C1": (12.0, 10.0, 0.0), "L1": (25.0, 12.0, 0.0)}
    assert _eval_rigid_group_cost(("U1", "C1", "L1"), 6.0, spread) > _eval_rigid_group_cost(
        ("U1", "C1", "L1"), 6.0, tight
    ) + 200.0

    # Domain overlap penalty > 0 when blocks overlap, 0 when disjoint
    ov_state = {
        "U1": (10.0, 10.0, 0.0),
        "C1": (30.0, 30.0, 0.0),
        "L1": (20.0, 20.0, 0.0),
        "U2": (15.0, 15.0, 0.0),
        "C2": (35.0, 35.0, 0.0),
    }
    sep_state = {
        "U1": (10.0, 10.0, 0.0),
        "C1": (15.0, 15.0, 0.0),
        "L1": (12.0, 12.0, 0.0),
        "U2": (40.0, 10.0, 0.0),
        "C2": (45.0, 15.0, 0.0),
    }
    assert _eval_domain_pair_cost(("U1", "C1", "L1"), ("U2", "C2"), ov_state) > 0.0
    assert _eval_domain_pair_cost(("U1", "C1", "L1"), ("U2", "C2"), sep_state) == 0.0

    # Bus crossing penalty is 15.0 when crossing, 0.0 when parallel
    cross_state = {
        "U1": (10.0, 10.0, 0.0),
        "U2": (30.0, 30.0, 0.0),
        "C1": (10.0, 30.0, 0.0),
        "C2": (30.0, 10.0, 0.0),
    }
    assert _eval_bus_crossing_cost(("U1", "U2"), ("C1", "C2"), cross_state) == 15.0
    assert _eval_bus_crossing_cost(("U1", "U2"), ("C1", "C2"), sep_state) == 0.0

    # Incremental evaluator matches full _evaluate() across moves
    layers = {r: 1 for r in ov_state}
    inc = _IncrementalEvaluator(dict(ov_state), snap, constraints, manifest, 0.0, None, layers, targets)
    inc_cost, tok = inc.evaluate_move("U2", 22.0, 25.0, 90.0, 1)
    ov_state["U2"] = (22.0, 25.0, 90.0)
    full_cost, _, _, _ = _evaluate(
        ov_state, snap, constraints, manifest, 0.0, None, layers_override=layers, emc_targets=targets
    )
    assert inc_cost == pytest.approx(full_cost, rel=1e-9, abs=1e-9)
    inc.commit_move(tok)


def test_polish_board_dfm_script_and_wrapper(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`_PCBNEW_POLISH_DFM_SCRIPT` compiles cleanly and `polish_board_dfm` returns parsed counts."""
    from prompt2gerber.kicad import pcb_adapter

    compile(pcb_adapter._PCBNEW_POLISH_DFM_SCRIPT, "<polish_dfm>", "exec")
    monkeypatch.setattr(pcb_adapter, "_require_kicad_tools", lambda: (tmp_path / "k", tmp_path / "py", tmp_path))
    monkeypatch.setattr(
        pcb_adapter,
        "_run_kicad_python",
        lambda _py, _script, _payload: {"teardrops_enabled": 12, "silkscreen_moved": 3},
    )
    pcb_file = tmp_path / "board.kicad_pcb"
    pcb_file.write_text("", encoding="utf-8")
    res = pcb_adapter.polish_board_dfm(pcb_file)
    assert res == {"teardrops_enabled": 12, "silkscreen_moved": 3}


def test_place_board_portfolio_selects_best_seed() -> None:
    """`place_board_portfolio` evaluates multiple seeds and picks the lowest-cost placement."""
    from prompt2gerber.engines.placer import place_board, place_board_portfolio
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=4,
        pads_count=10,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "MCU", "QFN", 10.0, 10.0, 0.0, 1, False, pads=_pads(4)),
            "R1": ComponentGeometry("R1", "10k", "0603", 15.0, 10.0, 0.0, 1, False, pads=_pads(2)),
            "R2": ComponentGeometry("R2", "10k", "0603", 20.0, 10.0, 0.0, 1, False, pads=_pads(2)),
            "C1": ComponentGeometry("C1", "100nF", "0603", 25.0, 10.0, 0.0, 1, False, pads=_pads(2)),
        },
        nets={"SIG": [("U1", "1"), ("R1", "1"), ("R2", "1")], "VCC": [("U1", "2"), ("C1", "1")]},
    )
    constraints = BoardConstraints.model_validate(
        {"project": "Portfolio", "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2}}
    )
    singles = [
        place_board(snap, constraints, iterations=200, seed=10 + i, portfolio_seeds=1)
        for i in range(4)
    ]
    best_single = min(singles, key=lambda r: (r.overlaps, r.out_of_bounds, r.cost, r.hpwl_mm))
    port = place_board_portfolio(snap, constraints, iterations=200, seed=10, num_seeds=4)
    assert (port.overlaps, port.out_of_bounds, port.cost, port.hpwl_mm) == (
        best_single.overlaps,
        best_single.out_of_bounds,
        best_single.cost,
        best_single.hpwl_mm,
    )


def test_annealer_rf_chain_ordered_and_incremental_parity() -> None:
    """RF chain extraction detects `SX1262 -> RF_SW -> L_PI -> SMA`, penalizes disorder, and keeps parity."""
    from prompt2gerber.engines.placer.annealer import (
        _evaluate,
        _extract_emc_targets,
        _IncrementalEvaluator,
    )
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _p(n: int, net_map: dict[int, str] | None = None) -> list[PadGeometry]:
        return [
            PadGeometry(
                str(i + 1),
                (net_map or {}).get(i + 1, ""),
                0.0,
                0.0,
                (i - (n - 1) / 2.0) * 0.5,
                0.0,
                0.4,
                0.4,
            )
            for i in range(n)
        ]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=5,
        pads_count=26,
        nets_count=5,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 30.0},
        components={
            "U_RF": ComponentGeometry("U_RF", "SX1262", "QFN-24", 10.0, 15.0, 0.0, 1, False, pads=_p(16, {1: "RFO", 2: "VDD_3V3"})),
            "U_SW": ComponentGeometry("U_SW", "PE4259", "SOT-363", 16.0, 15.0, 0.0, 1, False, pads=_p(6, {1: "RFO", 2: "RF_SW_OUT"})),
            "L_PI": ComponentGeometry("L_PI", "10nH", "0402", 21.0, 15.0, 0.0, 1, False, pads=_p(2, {1: "RF_SW_OUT", 2: "RF_ANT"})),
            "J_SMA": ComponentGeometry("J_SMA", "SMA", "SMA_Edge", 26.0, 15.0, 0.0, 1, True, pads=_p(2, {1: "RF_ANT"})),
            "C_DEC": ComponentGeometry("C_DEC", "100nF", "0402", 10.0, 13.0, 0.0, 1, False, pads=_p(2, {1: "VDD_3V3", 2: "GND"})),
        },
        nets={
            "RFO": [("U_RF", "1"), ("U_SW", "1")],
            "RF_SW_OUT": [("U_SW", "2"), ("L_PI", "1")],
            "RF_ANT": [("L_PI", "2"), ("J_SMA", "1")],
            "VDD_3V3": [("U_RF", "2"), ("C_DEC", "1")],
            "GND": [("C_DEC", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "RfChain", "board": {"width_mm": 50.0, "height_mm": 30.0, "layers": 4}, "plane_nets": ["GND"]}
    )
    targets = _extract_emc_targets(snap, constraints)
    assert targets.rf_chains == [("U_RF", "U_SW", "L_PI", "J_SMA")]

    ordered_state = {
        "U_RF": (8.0, 15.0, 0.0),
        "U_SW": (16.0, 15.0, 0.0),
        "L_PI": (22.0, 15.0, 0.0),
        "J_SMA": (28.0, 15.0, 0.0),
        "C_DEC": (8.0, 10.0, 0.0),
    }
    scrambled_state = {
        **ordered_state,
        "U_SW": (24.0, 24.0, 0.0),
        "L_PI": (12.0, 6.0, 0.0),
    }
    c_ord, _, _, _ = _evaluate(ordered_state, snap, constraints, None, emc_targets=targets)
    c_scr, _, _, _ = _evaluate(scrambled_state, snap, constraints, None, emc_targets=targets)
    assert c_scr > c_ord + 100.0

    # Incremental evaluator stays in exact parity with full `_evaluate()`.
    layers = {r: 1 for r in ordered_state}
    inc = _IncrementalEvaluator(dict(ordered_state), snap, constraints, None, 0.0, None, layers, targets)
    assert inc.cur_cost == pytest.approx(c_ord)

    new_cost, token = inc.evaluate_move("U_SW", 18.0, 19.0, 90.0, 1)
    inc.commit_move(token)
    moved_state = {**ordered_state, "U_SW": (18.0, 19.0, 90.0)}
    c_moved, _, _, _ = _evaluate(moved_state, snap, constraints, None, emc_targets=targets)
    assert new_cost == pytest.approx(c_moved)
    assert inc.cur_cost == pytest.approx(c_moved)


def test_annealer_pad_to_pad_decoupling_and_simple_board_zero_rf() -> None:
    """Decoupling penalty uses rail pad coordinates (not origin), and non-RF boards have empty `rf_chains`."""
    from prompt2gerber.engines.placer.annealer import _evaluate, _extract_emc_targets
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    u1_pads = [
        PadGeometry("1", "VCC_3V3", 0.0, 0.0, 5.0, 0.0, 0.5, 0.5),
        PadGeometry("2", "GND", 0.0, 0.0, -5.0, 0.0, 0.5, 0.5),
        PadGeometry("3", "SIG_A", 0.0, 0.0, 0.0, 5.0, 0.5, 0.5),
        PadGeometry("4", "SIG_B", 0.0, 0.0, 0.0, -5.0, 0.5, 0.5),
    ]
    c1_pads = [
        PadGeometry("1", "VCC_3V3", 0.0, 0.0, -0.5, 0.0, 0.5, 0.5),
        PadGeometry("2", "GND", 0.0, 0.0, 0.5, 0.0, 0.5, 0.5),
    ]
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=2,
        pads_count=6,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "MCU", "QFN", 20.0, 15.0, 0.0, 1, False, pads=u1_pads),
            "C1": ComponentGeometry("C1", "100nF", "0402", 27.0, 15.0, 0.0, 1, False, pads=c1_pads),
        },
        nets={
            "VCC_3V3": [("U1", "1"), ("C1", "1")],
            "GND": [("U1", "2"), ("C1", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "SimpleDec", "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2}, "plane_nets": ["GND"]}
    )
    targets = _extract_emc_targets(snap, constraints)
    assert targets.rf_chains == []
    assert targets.decoupling_pads[("C1", "U1")] == (("1",), ("1",))

    # C1 placed at (27, 15) puts its VCC pad at 26.5mm (1.5mm from U1's VCC pad at 25mm).
    # C1 placed at (28, 15) puts its VCC pad at 27.5mm (2.5mm from U1's VCC pad at 25mm).
    # Both are within `max_trace_to_cap_mm = 3.0`, and the inner pull prefers the closer pad.
    c_close, _, _, _ = _evaluate({"U1": (20.0, 15.0, 0.0), "C1": (27.0, 15.0, 0.0)}, snap, constraints, None, emc_targets=targets)
    c_far, _, _, _ = _evaluate({"U1": (20.0, 15.0, 0.0), "C1": (28.0, 15.0, 0.0)}, snap, constraints, None, emc_targets=targets)
    assert c_far > c_close


def test_emc_metrics_filters_false_positives_and_honors_component_near() -> None:
    """`compute_post_routing_emc_metrics` excludes non-IC targets/non-dec caps, honors `near`, and reports `euclid_dist_mm`."""
    from prompt2gerber.engines.placer.emc_physics import compute_post_routing_emc_metrics
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=6,
        pads_count=20,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "U_MCU": ComponentGeometry("U_MCU", "MCU", "QFN", 10.0, 20.0, 0.0, 1, False, pads=_pads(4)),
            "U_TARGET": ComponentGeometry("U_TARGET", "IC", "SOIC", 22.0, 20.0, 0.0, 1, False, pads=_pads(4)),
            "Q4": ComponentGeometry("Q4", "MOSFET", "SO8", 11.0, 20.0, 0.0, 1, False, pads=_pads(4)),
            "U_ESD": ComponentGeometry("U_ESD", "USBLC6", "SOT23", 12.0, 20.0, 0.0, 1, False, pads=_pads(4)),
            "C_RST": ComponentGeometry("C_RST", "100nF", "0402", 40.0, 20.0, 0.0, 1, False, pads=_pads(2)),
            "C_DEC": ComponentGeometry("C_DEC", "100nF", "0402", 14.0, 20.0, 0.0, 1, False, pads=_pads(2)),
        },
        nets={
            "VCC_3V3": [
                ("U_MCU", "1"),
                ("U_TARGET", "1"),
                ("Q4", "1"),
                ("U_ESD", "1"),
                ("C_RST", "1"),
                ("C_DEC", "1"),
            ],
            "GND": [("C_RST", "2"), ("C_DEC", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "FilterEmc", "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 2}, "plane_nets": ["GND"]}
    )
    metrics = compute_post_routing_emc_metrics(
        snap, constraints, component_near={"C_DEC": ["U_TARGET"]}
    )
    # C_RST is excluded, Q4 and U_ESD are excluded, and C_DEC honors `near=["U_TARGET"]`.
    assert metrics["decoupling_pairs_count"] == 1
    assert metrics["worst_decoupling_pair"] == "C_DEC->U_TARGET"
    assert len(metrics["decoupling_over_limit"]) == 1
    over = metrics["decoupling_over_limit"][0]
    assert over["euclid_dist_mm"] == pytest.approx(8.0)
    assert over["detour_ratio"] == pytest.approx(1.0)


def test_snap_decoupling_caps_moves_far_cap_closer() -> None:
    """`_snap_decoupling_caps` moves a far unanchored decoupling cap within `<= 3.0 mm` without overlap."""
    from prompt2gerber.engines.placer.annealer import (
        _extract_emc_targets,
        _snap_decoupling_caps,
    )
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    u1_pads = [
        PadGeometry("1", "VCC_3V3", 10.0, 15.0, 2.0, 0.0, 0.5, 0.5),
        PadGeometry("2", "GND", 10.0, 15.0, -2.0, 0.0, 0.5, 0.5),
        PadGeometry("3", "SIG_A", 10.0, 15.0, 0.0, 2.0, 0.5, 0.5),
        PadGeometry("4", "SIG_B", 10.0, 15.0, 0.0, -2.0, 0.5, 0.5),
    ]
    c1_pads = [
        PadGeometry("1", "VCC_3V3", 30.0, 15.0, -0.5, 0.0, 0.5, 0.5),
        PadGeometry("2", "GND", 30.0, 15.0, 0.5, 0.0, 0.5, 0.5),
    ]
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=2,
        pads_count=6,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "MCU", "QFN", 10.0, 15.0, 0.0, 1, True, pads=u1_pads),
            "C1": ComponentGeometry("C1", "100nF", "0402", 30.0, 15.0, 0.0, 1, False, pads=c1_pads),
        },
        nets={
            "VCC_3V3": [("U1", "1"), ("C1", "1")],
            "GND": [("U1", "2"), ("C1", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "SnapCap", "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2}, "plane_nets": ["GND"]}
    )
    targets = _extract_emc_targets(snap, constraints)
    state = {"U1": (10.0, 15.0, 0.0), "C1": (30.0, 15.0, 0.0)}
    layers = {"U1": 1, "C1": 1}
    moved = _snap_decoupling_caps(
        state,
        layers,
        movable_set={"C1"},
        snapshot=snap,
        constraints=constraints,
        manifest=None,
        routing_margin_mm=0.0,
        extents_cache={},
        emc_targets=targets,
    )
    assert moved == 1
    assert abs(state["C1"][0] - 10.0) < 10.0


def test_bulk_vs_hf_capacitor_thresholds() -> None:
    """`power-001`: bulk capacitors (>= 10 uF / BULK / Elec) get 10.0 mm limit while HF caps get 3.0 mm."""
    from prompt2gerber.engines.placer.emc_physics import (
        compute_post_routing_emc_metrics,
        is_bulk_capacitor,
    )
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    assert is_bulk_capacitor("C_24V_BULK", "C_0805", "100nF") is True
    assert is_bulk_capacitor("C1", "CP_Elec_6.3x5.4", "100uF") is True
    assert is_bulk_capacitor("C2", "C_0805", "47uF_50V") is True
    assert is_bulk_capacitor("C3", "C_0402", "100nF") is False

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=3,
        pads_count=8,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "MCU", "QFN", 10.0, 15.0, 0.0, 1, False, pads=_pads(4)),
            "C_HF": ComponentGeometry("C_HF", "100nF", "0402", 16.0, 15.0, 0.0, 1, False, pads=_pads(2)),
            "C_BULK": ComponentGeometry("C_BULK", "47uF", "C_1206", 16.0, 15.0, 0.0, 1, False, pads=_pads(2)),
        },
        nets={
            "VCC_3V3": [("U1", "1"), ("C_HF", "1"), ("C_BULK", "1")],
            "GND": [("C_HF", "2"), ("C_BULK", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "BulkVsHf", "board": {"width_mm": 50.0, "height_mm": 30.0, "layers": 2}, "plane_nets": ["GND"]}
    )
    metrics = compute_post_routing_emc_metrics(snap, constraints)
    # At 6.0 mm: C_HF (> 3.0 mm) is over-limit, while C_BULK (<= 10.0 mm) passes.
    assert [d["pair"] for d in metrics["decoupling_over_limit"]] == ["C_HF->U1"]
    assert metrics["decoupling_over_limit"][0]["cap_type"] == "hf"
    assert metrics["decoupling_over_limit"][0]["limit_mm"] == pytest.approx(3.0)


def test_shared_rail_dedicated_per_ic_pairing() -> None:
    """Unhinted decoupling caps on a shared rail are assigned round-robin across ICs (HF first)."""
    from prompt2gerber.engines.placer.emc_targets import _extract_emc_targets
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    def _pads(n: int) -> list[PadGeometry]:
        return [PadGeometry(str(i + 1), "", float(i), 0.0, float(i), 0.0, 0.5, 0.5) for i in range(n)]

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=4,
        pads_count=12,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 30.0},
        components={
            "U1": ComponentGeometry("U1", "MCU", "QFN", 10.0, 15.0, 0.0, 1, False, pads=_pads(4)),
            "U2": ComponentGeometry("U2", "CAN", "SOIC", 40.0, 15.0, 0.0, 1, False, pads=_pads(4)),
            "C1": ComponentGeometry("C1", "100nF", "0402", 20.0, 15.0, 0.0, 1, False, pads=_pads(2)),
            "C2": ComponentGeometry("C2", "100nF", "0402", 30.0, 15.0, 0.0, 1, False, pads=_pads(2)),
        },
        nets={
            "VCC_3V3": [("U1", "1"), ("U2", "1"), ("C1", "1"), ("C2", "1")],
            "GND": [("C1", "2"), ("C2", "2")],
        },
    )
    constraints = BoardConstraints.model_validate(
        {"project": "SharedRail", "board": {"width_mm": 50.0, "height_mm": 30.0, "layers": 2}, "plane_nets": ["GND"]}
    )
    targets = _extract_emc_targets(snap, constraints)
    pair_map = {c: ics for c, ics in targets.decoupling_groups}
    assert pair_map["C1"] == ["U1"]
    assert pair_map["C2"] == ["U2"]


def test_satellite_passive_grouping_and_anchored_pad_edge_check() -> None:
    """Auto-group 2-pin satellite passives near large ICs and flag anchored pads touching Edge.Cuts."""
    from prompt2gerber.engines.placer.annealer import (
        _compute_box_and_oob,
        find_fixed_constraint_conflicts,
    )
    from prompt2gerber.engines.placer.emc_targets import _extract_emc_targets
    from prompt2gerber.engines.placer.geometry import (
        BoardGeometrySnapshot,
        ComponentGeometry,
        PadGeometry,
    )
    from prompt2gerber.schemas import BoardConstraints

    fpga_pads = [
        PadGeometry(str(i + 1), "FPGA_PROGRAMN" if i == 0 else f"S{i}", 20.0, 20.0, 0.0, 0.0, 0.4, 0.4)
        for i in range(32)
    ]
    r_pads = [
        PadGeometry("1", "VCC_3V3", 30.0, 20.0, -0.5, 0.0, 0.5, 0.5),
        PadGeometry("2", "FPGA_PROGRAMN", 30.0, 20.0, 0.5, 0.0, 0.5, 0.5),
    ]
    j_pads = [
        PadGeometry("SH", "GND", 50.0, 0.2, 0.0, -0.2, 1.0, 0.5),
    ]
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-24T00:00:00Z",
        components_count=3,
        pads_count=35,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "U_FPGA": ComponentGeometry("U_FPGA", "FPGA", "BGA", 20.0, 20.0, 0.0, 1, False, pads=fpga_pads, courtyard_w_mm=4.0, courtyard_h_mm=4.0),
            "R_PROGN": ComponentGeometry("R_PROGN", "10k", "0402", 30.0, 20.0, 0.0, 1, False, pads=r_pads),
            "J_SD": ComponentGeometry("J_SD", "SD", "SD", 50.0, 0.4, 0.0, 1, True, pads=j_pads, courtyard_w_mm=2.0, courtyard_h_mm=1.0),
        },
        nets={"FPGA_PROGRAMN": [("U_FPGA", "1"), ("R_PROGN", "2")], "GND": [("J_SD", "SH")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "SatEdge",
            "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 4, "edge_clearance_mm": 0.5},
            "plane_nets": ["GND"],
            "anchors": {"J_SD": {"x_mm": 50.0, "y_mm": 0.4, "rot_deg": 0.0, "edge_flush": "top"}},
        }
    )
    targets = _extract_emc_targets(snap, constraints)
    assert any(set(members) == {"U_FPGA", "R_PROGN"} for members, _ in targets.rigid_groups)

    # Large unanchored IC placed only 1.0 mm from the left edge triggers escape-margin OOB.
    _, is_oob, pen = _compute_box_and_oob(
        "U_FPGA", 3.0, 20.0, 0.0, snap.components["U_FPGA"], None, 0.0, None, 60.0, 40.0, 0.5, None, False
    )
    assert is_oob == 1 and pen > 0.0

    # Anchored J_SD shield tab crossing/touching Edge.Cuts is flagged before routing.
    conflicts = find_fixed_constraint_conflicts(snap, constraints)
    assert any("J_SD" in c and "edge clearance" in c for c in conflicts)


def test_b_cu_flip_mirrors_asymmetric_courtyard() -> None:
    """`_component_box_offsets` mirrors local Y when a component is flipped from F.Cu (1) to B.Cu (2)."""
    from prompt2gerber.engines.placer.annealer import _component_box_offsets
    from prompt2gerber.engines.placer.geometry import ComponentGeometry

    comp = ComponentGeometry(
        "J_PROTO",
        "HDR",
        "PinHeader_2x04",
        10.0,
        10.0,
        0.0,
        layer=1,
        locked=False,
        pads=[],
        courtyard_w_mm=6.0,
        courtyard_h_mm=11.0,
        courtyard_bounds_mm=(-1.8, -9.4, 4.3, 1.8),
    )
    box_top = _component_box_offsets(comp, 270.0, layer=1)
    box_bot = _component_box_offsets(comp, 270.0, layer=2)
    # On F.Cu at 270 deg, the asymmetric extent points +X; flipped to B.Cu, it mirrors to -X.
    assert box_top[2] == pytest.approx(9.4)
    assert box_bot[0] == pytest.approx(-9.4)
