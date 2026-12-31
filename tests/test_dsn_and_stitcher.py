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
    # Includes +0.002mm rounding guard (0.256mm = 10.08 mil)
    assert "(rule (width 20.00) (clearance 10.08))" in patched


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


def test_dsn_patcher_splits_multiline_classes_and_width_alias() -> None:
    """`DsnPatcher` splits multi-line `kicad_default` nets and accepts `width_mm`."""
    sample_dsn = (
        "(pcb demo.dsn\n"
        "  (resolution um 10)\n"
        "  (network\n"
        "    (class kicad_default VIN_12V GND\n"
        "      SIG_A\n"
        "      (circuit\n"
        "        (use_via Via[0-1]_600:300_um)\n"
        "      )\n"
        "      (rule (width 250.00) (clearance 200.00))\n"
        "    )\n"
        "  )\n"
        ")\n"
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "Demo",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
            "anchors": {},
            "net_classes": {
                "Power_12V": {"nets": ["VIN_12V"], "width_mm": 0.5, "clearance_mm": 0.25},
                "GND": {"nets": ["GND"], "width_mm": 0.3, "clearance_mm": 0.2},
            },
        }
    )

    patched = DsnPatcher(constraints).patch(sample_dsn)
    # Clearances include +0.002mm rounding guard against FastRoute/SES integer-grid rounding.
    assert "(class kicad_default_Power_12V VIN_12V" in patched
    assert "(rule (width 500.00) (clearance 252.00))" in patched
    assert "(class kicad_default_GND GND" in patched
    assert "(rule (width 300.00) (clearance 202.00))" in patched
    assert "(class kicad_default_default SIG_A" in patched
    assert "(rule (width 250.00) (clearance 202.00))" in patched
    assert "(use_via Via[0-1]_600:300_um)" in patched


def test_compute_stitching_vias_avoids_keepouts_and_mounting_holes() -> None:
    """`compute_stitching_vias` skips footprint keepouts, `keepout_zones`, and `mounting_holes`."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-01T00:00:00Z",
        components_count=0,
        pads_count=0,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={},
        nets={},
        keepout_rects=[(0.0, 0.0, 20.0, 15.0)],
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "Demo",
            "version": "0.1.0",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 4,
                "mounting_holes": [{"x_mm": 30.0, "y_mm": 20.0, "diameter_mm": 3.2}],
            },
            "anchors": {},
            "keepout_zones": [{"x_mm": 20.0, "y_mm": 0.0, "width_mm": 20.0, "height_mm": 15.0}],
            "plane_nets": ["GND"],
        }
    )

    vias = compute_stitching_vias(snapshot, constraints, grid_step_mm=5.0)
    assert len(vias) > 0
    for via in vias:
        assert via.y_mm > 15.3
        assert ((via.x_mm - 30.0) ** 2 + (via.y_mm - 20.0) ** 2) ** 0.5 >= 2.6


def test_compute_stitching_vias_respects_outline_polygon() -> None:
    """`compute_stitching_vias` places vias strictly inside custom `outline_polygon_mm`."""
    # L-shaped board: 40x30 bounding box with top-right 20x15 notch removed
    l_poly = [[0.0, 0.0], [20.0, 0.0], [20.0, 15.0], [40.0, 15.0], [40.0, 30.0], [0.0, 30.0]]
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-02T00:00:00Z",
        components_count=0,
        pads_count=0,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={},
        nets={},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "LShape",
            "version": "0.1.0",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 4,
                "outline_polygon_mm": l_poly,
            },
            "anchors": {},
            "plane_nets": ["GND"],
        }
    )

    vias = compute_stitching_vias(snapshot, constraints, grid_step_mm=5.0)
    assert len(vias) > 0
    for via in vias:
        assert not (via.x_mm >= 19.0 and via.y_mm <= 16.0)


def test_compute_stitching_vias_avoids_routed_tracks_and_vias() -> None:
    """`compute_stitching_vias` skips coordinates colliding with routed tracks or vias."""
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-03T00:00:00Z",
        components_count=0,
        pads_count=0,
        nets_count=1,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 20.0, "height_mm": 20.0},
        components={},
        nets={},
        routed_tracks=[(0.0, 1.5, 20.0, 1.5, 0.25, "USB_D-")],
        routed_vias=[(1.5, 11.5, 0.6, "SIG")],
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "TrackAvoid",
            "version": "0.1.0",
            "board": {"width_mm": 20.0, "height_mm": 20.0, "layers": 4},
            "anchors": {},
            "plane_nets": ["GND"],
        }
    )

    vias = compute_stitching_vias(snapshot, constraints, grid_step_mm=5.0)
    for via in vias:
        assert abs(via.y_mm - 1.5) >= 0.75
        assert ((via.x_mm - 1.5) ** 2 + (via.y_mm - 11.5) ** 2) ** 0.5 >= 0.95


def test_dsn_patcher_injects_per_class_via_and_layer_restrictions() -> None:
    """`DsnPatcher` injects custom via padstacks and `(use_layer ...)` per net class."""
    sample_dsn = (
        "(pcb demo.dsn\n"
        "  (resolution um 10)\n"
        "  (structure\n"
        "    (layer F.Cu (type signal))\n"
        "    (layer In1.Cu (type signal))\n"
        "    (layer In2.Cu (type signal))\n"
        "    (layer B.Cu (type signal))\n"
        '    (via "Via[0-3]_600:300_um")\n'
        "  )\n"
        "  (library\n"
        '    (padstack "Via[0-3]_600:300_um"\n'
        "      (shape (circle F.Cu 600))\n"
        "      (attach off)\n"
        "    )\n"
        "  )\n"
        "  (network\n"
        "    (class kicad_default +12V RF_IN SIG1\n"
        "      (circuit\n"
        '        (use_via "Via[0-3]_600:300_um")\n'
        "      )\n"
        "      (rule (width 200) (clearance 200))\n"
        "    )\n"
        "  )\n"
        ")\n"
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "RichDsn",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
            "anchors": {},
            "net_classes": {
                "default": {"track_width_mm": 0.25, "clearance_mm": 0.2},
                "POWER": {
                    "nets": ["+12V"],
                    "track_width_mm": 0.5,
                    "clearance_mm": 0.25,
                    "via_diameter_mm": 0.8,
                    "via_drill_mm": 0.4,
                },
                "RF": {
                    "nets": ["RF_IN"],
                    "track_width_mm": 0.3,
                    "clearance_mm": 0.2,
                    "layers": ["F.Cu", "NON_EXISTENT_LAYER"],
                },
            },
        }
    )

    patched = DsnPatcher(constraints).patch(sample_dsn)
    assert '(via "Via[0-3]_800:400_um")' in patched
    assert '(padstack "Via[0-3]_800:400_um"' in patched
    assert "(shape (circle F.Cu 800))" in patched
    assert "(shape (circle B.Cu 800))" in patched
    assert '(use_via "Via[0-3]_800:400_um")' in patched
    assert "(use_layer F.Cu)" in patched
    assert "NON_EXISTENT_LAYER" not in patched
    # Default net keeps original via and preserves 0.15mm/0.127mm if configured
    assert '(use_via "Via[0-3]_600:300_um")' in patched


def test_dsn_patcher_preserves_fine_track_width_for_fabricator() -> None:
    """`DsnPatcher` honors `track_width_mm` down to the fabricator minimum (no 0.20mm clamp)."""
    sample_dsn = (
        "(pcb fine.dsn\n"
        "  (resolution um 10)\n"
        "  (network\n"
        "    (class kicad_default SIG1\n"
        "      (rule (width 200) (clearance 200))\n"
        "    )\n"
        "  )\n"
        ")\n"
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "FineWidth",
            "version": "0.1.0",
            "fabricator_profile": "jlcpcb",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
            "anchors": {},
            "net_classes": {
                "default": {"track_width_mm": 0.15, "clearance_mm": 0.127},
            },
        }
    )

    patched = DsnPatcher(constraints).patch(sample_dsn)
    # 0.15mm = 150um, 0.127mm + 0.002mm rounding guard = 129um
    assert "(rule (width 150.00) (clearance 129.00))" in patched


def test_compute_stitching_vias_places_return_gnd_via_near_high_speed_via() -> None:
    """`si-005`: high-speed signal via receives a nearby GND return via within 2.0 mm."""
    import math

    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=0,
        pads_count=0,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={},
        nets={},
        routed_vias=[(20.0, 15.0, 0.6, "USB_DP")],
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "ReturnVia",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
            "plane_nets": ["GND"],
            "differential_pairs": [{"p": "USB_DP", "n": "USB_DM"}],
        }
    )

    vias = compute_stitching_vias(snapshot, constraints, grid_step_mm=15.0)
    assert any(math.hypot(v.x_mm - 20.0, v.y_mm - 15.0) <= 2.0 for v in vias)


def test_explicit_high_speed_nets_and_net_class_flag_drive_weights_and_return_vias() -> None:
    """`high_speed_nets` and `net_classes.*.high_speed` drive both HPWL weights and `si-005` vias."""
    import math

    from prompt2gerber.engines.placer.emc_targets import _compute_net_weights

    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-16T00:00:00Z",
        components_count=0,
        pads_count=0,
        nets_count=3,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 30.0},
        components={},
        nets={"SIG_FAST_A": [], "SIG_FAST_B": [], "GPIO_SLOW": []},
        routed_vias=[(20.0, 15.0, 0.6, "SIG_FAST_A"), (10.0, 15.0, 0.6, "SIG_FAST_B")],
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "ExplicitHS",
            "version": "0.1.0",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
            "plane_nets": ["GND"],
            "high_speed_nets": ["SIG_FAST_A"],
            "net_classes": {"FAST": {"nets": ["SIG_FAST_B"], "high_speed": True}},
        }
    )

    weights = _compute_net_weights(snap, constraints)
    assert weights["SIG_FAST_A"] == 5.0
    assert weights["SIG_FAST_B"] == 5.0
    assert weights["GPIO_SLOW"] == 1.0

    vias = compute_stitching_vias(snap, constraints, grid_step_mm=20.0)
    assert any(math.hypot(v.x_mm - 20.0, v.y_mm - 15.0) <= 2.0 for v in vias)
    assert any(math.hypot(v.x_mm - 10.0, v.y_mm - 15.0) <= 2.0 for v in vias)
