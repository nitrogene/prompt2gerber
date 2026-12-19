"""Tests for `prompt2gerber.pcb_inspect` and `prompt2gerber pcb inspect`."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
)
from prompt2gerber.pcb_inspect import inspect_pcb_workspace, inspect_snapshot_region
from prompt2gerber.scaffolder import scaffold_project


def _sample_snapshot() -> BoardGeometrySnapshot:
    return BoardGeometrySnapshot(
        extracted_at="2026-12-18T00:00:00Z",
        components_count=2,
        pads_count=2,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 40.0},
        components={
            "U2": ComponentGeometry(
                designator="U2",
                primitive_id="U2",
                footprint="BGA-285",
                x_mm=15.0,
                y_mm=50.0,
                rotation=0.0,
                layer=1,
                locked=False,
                pads=[PadGeometry("N6", "VCC_2V5", 14.45, 51.2, -0.55, 1.2, 0.25, 0.25)],
                courtyard_w_mm=10.0,
                courtyard_h_mm=10.0,
            ),
            "R1": ComponentGeometry(
                designator="R1",
                primitive_id="R1",
                footprint="0603",
                x_mm=40.0,
                y_mm=10.0,
                rotation=0.0,
                layer=1,
                locked=False,
                pads=[PadGeometry("1", "SIG_A", 39.2, 10.0, -0.8, 0.0, 0.8, 0.9)],
                courtyard_w_mm=2.5,
                courtyard_h_mm=1.5,
            ),
        },
        nets={"VCC_2V5": [("U2", "N6")], "SIG_A": [("R1", "1")]},
        routed_tracks=[
            [14.0, 51.0, 16.0, 51.0, 0.15, "VCC_2V5"],
            [39.0, 10.0, 42.0, 10.0, 0.20, "SIG_A"],
        ],
        routed_vias=[
            [14.6, 51.1, 0.25, "VCC_2V5"],
            [40.0, 10.0, 0.45, "GND"],
        ],
    )


def test_inspect_snapshot_region_filters_by_radius() -> None:
    snap = _sample_snapshot()
    region = inspect_snapshot_region(snap, x_mm=14.45, y_mm=51.2, radius_mm=1.5)
    assert [p["ref"] for p in region["pads"]] == ["U2"]
    assert region["pads"][0]["pad"] == "N6"
    assert [v["net"] for v in region["vias"]] == ["VCC_2V5"]
    assert [t["net"] for t in region["tracks"]] == ["VCC_2V5"]


def test_inspect_pcb_workspace_and_cli_drc(tmp_path: Path) -> None:
    ws, _ = scaffold_project(tmp_path / "InspectProj", agent="antigravity")
    (ws / "InspectProj.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
    drc_path = ws / "fab" / "reports" / "drc.json"
    drc_path.parent.mkdir(parents=True, exist_ok=True)
    drc_path.write_text(
        json.dumps(
            {
                "violations": [
                    {
                        "type": "clearance",
                        "severity": "error",
                        "description": "Clearance violation",
                        "items": [{"description": "Via [VCC_2V5]", "pos": {"x": 14.5, "y": 51.1}}],
                    }
                ],
                "unconnected_items": [],
            }
        ),
        encoding="utf-8",
    )

    snap = _sample_snapshot()
    with patch("prompt2gerber.pcb_inspect.extract_board_geometry", return_value=snap):
        report = inspect_pcb_workspace(ws, ref="U2", radius_mm=2.0, include_drc=True)
        assert report["component"]["ref"] == "U2"
        assert len(report["region"]["pads"]) == 1
        assert report["drc"]["violations_total"] == 1
        assert report["drc"]["violations"][0]["nearby"]["vias"][0]["net"] == "VCC_2V5"

        runner = CliRunner()
        res = runner.invoke(app, ["pcb", "inspect", str(ws), "--drc"])
        assert res.exit_code == 0, res.output
        parsed = json.loads(res.output)
        assert parsed["drc"]["violations_total"] == 1


def test_pcbnew_build_script_emits_npth_mounting_holes() -> None:
    """`_PCBNEW_BUILD_SCRIPT` drills NPTH footprints for `board.mounting_holes`."""
    from prompt2gerber.kicad import pcb_adapter

    script = pcb_adapter._PCBNEW_BUILD_SCRIPT
    assert "PAD_ATTRIB_NPTH" in script
    assert 'board_cfg.get("mounting_holes")' in script
    assert "SetExcludedFromBOM(True)" in script


def test_side_overrides_negative_rail_symbol_fallback_and_usb4105_override(tmp_path: Path) -> None:
    """Verify unanchored `side_overrides`, negative `power_rails`, DB `.kicad_sym` fallback, and `USB4105` override."""
    from prompt2gerber.engines.group_rules import validate_component_groups
    from prompt2gerber.engines.placer.annealer import place_board
    from prompt2gerber.kicad.sch_compiler import _ensure_missing_symbols_from_db
    from prompt2gerber.schemas import BoardConstraints, Netlist
    from prompt2gerber.schemas.component_db import get_builtin_footprints_dir

    # 1. Negative power rail (e.g., charge-pump -3.3V) is accepted
    nl = Netlist.model_validate(
        {
            "project": "NegRail",
            "power_rails": {"AMP_HPVSS": {"nominal_v": -3.3, "type": "linear"}},
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "block": "main",
                    "role": "resistor",
                },
                "U_XMOS": {
                    "symbol": "XMOS:XU208-256-TQ64",
                    "footprint": "Package_QFP:TQFP-64-1EP_10x10mm_P0.5mm_EP5.305x5.305mm",
                    "mpn": "XU208-256-TQ64",
                    "block": "main",
                    "role": "mcu",
                },
            },
            "nets": [{"name": "AMP_HPVSS", "connections": [{"ref": "R1", "pin": "1"}, {"ref": "R1", "pin": "2"}]}],
        }
    )
    gr = validate_component_groups(nl)
    assert not any(e.rule == "power_rail_voltage" for e in gr.errors)

    # 2. DB .kicad_sym fallback generates XMOS.kicad_sym
    sym_dir = tmp_path / "libs" / "symbols"
    overrides = _ensure_missing_symbols_from_db(nl, sym_dir, None)
    assert overrides == {"U_XMOS": "XMOS:XU208-256-TQ64"}
    assert (sym_dir / "XMOS.kicad_sym").is_file()
    assert '(symbol "XU208-256-TQ64"' in (sym_dir / "XMOS.kicad_sym").read_text(encoding="utf-8")

    # 3. Unanchored side_overrides places component on B.Cu
    snap = _sample_snapshot()
    bc = BoardConstraints.model_validate(
        {
            "project": "SideTest",
            "board": {"width_mm": 60.0, "height_mm": 50.0, "layers": 4},
            "side_overrides": {"R1": "B.Cu"},
        }
    )
    assert bc.side_overrides["R1"] == "bottom"
    placed = place_board(snap, bc, iterations=50, auto_scale_iterations=False)
    assert placed.placements["R1"]["side"] == "bottom"

    # 4. Builtin USB4105 override exists in data/footprints
    fp_dir = get_builtin_footprints_dir()
    assert fp_dir is not None
    usb_fp = fp_dir / "Connector_USB.pretty" / "USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal.kicad_mod"
    assert usb_fp.is_file()


def test_hole_clearance_sync_inner_layer_guard_and_near_hints(tmp_path: Path) -> None:
    """Verify `min_hole_clearance` sync, `dsn_patcher` F.Cu guard, and `component_near` decoupling pinning."""
    from prompt2gerber.engines.freerouting.dsn_patcher import DsnPatcher
    from prompt2gerber.engines.placer.annealer import _extract_emc_targets
    from prompt2gerber.kicad.pcb_adapter import sync_kicad_pro_design_rules
    from prompt2gerber.schemas import BoardConstraints

    # 1. min_hole_clearance syncs to 0.12mm for jlcpcb-hdi
    pro = tmp_path / "bga.kicad_pro"
    pro.write_text(json.dumps({"board": {"design_settings": {"rules": {}}}, "net_settings": {"classes": []}}), encoding="utf-8")
    bc_hdi = BoardConstraints.model_validate(
        {"project": "BGA", "fabricator_profile": "jlcpcb-hdi", "board": {"width_mm": 80.0, "height_mm": 60.0, "layers": 6}}
    )
    assert sync_kicad_pro_design_rules(pro, bc_hdi) is True
    pro_data = json.loads(pro.read_text(encoding="utf-8"))
    assert pro_data["board"]["design_settings"]["rules"]["min_hole_clearance"] == 0.12

    # 2. dsn_patcher auto-includes F.Cu when a net_class specifies inner-only layers
    dsn_in = (
        "(pcb demo\n"
        "  (structure (layer F.Cu (type signal)) (layer In1.Cu (type power)) (layer In2.Cu (type signal)) (layer B.Cu (type signal)))\n"
        "  (network (net SIG1 (pins U1-1)) (class kicad_default SIG1 (rule (width 200) (clearance 200))))\n"
        ")"
    )
    bc_inner = BoardConstraints.model_validate(
        {
            "project": "Audio",
            "board": {"width_mm": 75.0, "height_mm": 50.0, "layers": 4},
            "net_classes": {"ANALOG_AUDIO": {"nets": ["SIG1"], "track_width_mm": 0.2, "clearance_mm": 0.2, "layers": ["In2.Cu"]}},
        }
    )
    patched = DsnPatcher(bc_inner).patch(dsn_in)
    assert "(use_layer F.Cu In2.Cu)" in patched

    # 3. _extract_emc_targets honors explicit component_near pinning
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-19T00:00:00Z",
        components_count=3,
        pads_count=10,
        nets_count=2,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 40.0, "height_mm": 25.0},
        components={
            "U1": ComponentGeometry("U1", "U1", "SOT23-5", 10.0, 10.0, 0.0, 1, False, [PadGeometry(str(i), "VCC_3V3" if i == 1 else "GND", 10.0, 10.0, 0.0, 0.0, 0.5, 0.5) for i in range(1, 5)]),
            "U2": ComponentGeometry("U2", "U2", "DFN-4", 30.0, 10.0, 0.0, 1, False, [PadGeometry(str(i), "VCC_3V3" if i == 1 else "GND", 30.0, 10.0, 0.0, 0.0, 0.5, 0.5) for i in range(1, 5)]),
            "C3": ComponentGeometry("C3", "C3", "0603", 20.0, 10.0, 0.0, 1, False, [PadGeometry("1", "VCC_3V3", 19.5, 10.0, -0.5, 0.0, 0.5, 0.5), PadGeometry("2", "GND", 20.5, 10.0, 0.5, 0.0, 0.5, 0.5)]),
        },
        nets={"VCC_3V3": [("U1", "1"), ("U2", "1"), ("C3", "1")], "GND": [("U1", "2"), ("U2", "2"), ("C3", "2")]},
    )
    emc = _extract_emc_targets(snap, bc_inner, component_near={"C3": ["U2"]})
    assert emc.decoupling_groups == [("C3", ["U2"])]


def test_asymmetric_bounds_component_db_and_post_drc_hardening(tmp_path: Path) -> None:
    """Verify asymmetric `courtyard_bounds_mm`, 144-pin ECP5 / 8-pin TPS54331 DBs, and DRC repair."""
    from prompt2gerber.engines.placer.annealer import _component_box_offsets
    from prompt2gerber.kicad.pcb_adapter import parse_drc_repair_targets, parse_drc_reroute_nets
    from prompt2gerber.schemas import load_component_db
    from prompt2gerber.schemas.component_db import get_builtin_components_dir

    # 1. Asymmetric pin-1-origin footprint bounds do not double their courtyard
    comp = ComponentGeometry(
        designator="J1",
        primitive_id="J1",
        footprint="TerminalBlock:MKDS_1,5-2-5,08",
        x_mm=10.0,
        y_mm=10.0,
        rotation=0.0,
        layer=1,
        locked=False,
        courtyard_w_mm=10.0,
        courtyard_h_mm=7.0,
        courtyard_bounds_mm=(-2.5, -3.5, 7.5, 3.5),
    )
    assert _component_box_offsets(comp, 0.0) == (-2.5, -3.5, 7.5, 3.5)
    dx0, dy0, dx1, dy1 = _component_box_offsets(comp, 90.0)
    assert round(dx1 - dx0, 3) == 7.0
    assert round(dy1 - dy0, 3) == 10.0

    # 2. Complete ECP5 TQFP144 (144 pins) & TPS54331DR (8 pins) in builtin component DB
    builtin_dir = get_builtin_components_dir()
    assert builtin_dir is not None
    db = load_component_db([builtin_dir])
    assert len(db["LFE5U-25F-6TN144C"].pins) == 144
    assert len(db["TPS54331DR"].pins) == 8
    assert db["TPS54331DR"].family == "power"
    assert len(db) >= 28

    # 3. parse_drc_repair_targets catches unconnected stitching vias and ignores unconnected-(...) nets
    drc_file = tmp_path / "drc.json"
    drc_file.write_text(
        json.dumps(
            {
                "violations": [
                    {
                        "type": "shorting_items",
                        "items": [
                            {"description": "Pad 4 [unconnected-(U_REG_2V5-Pad4)]", "pos": {"x": 5.0, "y": 5.0}},
                            {"description": "Track [VCC_2V5]", "pos": {"x": 5.1, "y": 5.0}},
                        ],
                    }
                ],
                "unconnected_items": [
                    {
                        "items": [
                            {"description": "Via [GND] on F.Cu - B.Cu", "pos": {"x": 20.0, "y": 15.0}},
                        ]
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    remove_vias, _ = parse_drc_repair_targets(drc_file, [{"x_mm": 20.0, "y_mm": 15.0, "net": "GND"}])
    assert remove_vias == [(20.0, 15.0)]
    reroute_nets = parse_drc_reroute_nets(drc_file)
    assert reroute_nets == {"VCC_2V5", "GND"}


def test_kicad_rotation_lib_tables_and_build_report_on_drc_fail(tmp_path: Path) -> None:
    """Verify KiCad Y-down CCW `rotate_vector`, local lib tables, and `build_report.md` on DRC fail."""
    from prompt2gerber.engines.placer.annealer import PlacementResult
    from prompt2gerber.engines.placer.geometry import rotate_vector
    from prompt2gerber.kicad.pcb_adapter import DrcReport
    from prompt2gerber.kicad.sch_compiler import _ensure_project_lib_tables
    from prompt2gerber.orchestrator import write_build_reports
    from prompt2gerber.pipeline2 import Pipeline2Result
    from prompt2gerber.schemas import Netlist
    from prompt2gerber.schemas.component_db import get_builtin_footprints_dir

    # 1. KiCad Y-down CCW +90 deg rotates (0, +2.54) to (+2.54, 0)
    rx, ry = rotate_vector(0.0, 2.54, 90.0)
    assert round(rx, 4) == 2.54
    assert round(ry, 4) == 0.0

    # 2. _ensure_project_lib_tables writes sym-lib-table and fp-lib-table
    (tmp_path / "libs" / "symbols").mkdir(parents=True)
    (tmp_path / "libs" / "symbols" / "Custom.kicad_sym").write_text("(kicad_symbol_lib)\n", encoding="utf-8")
    (tmp_path / "libs" / "footprints" / "Custom.pretty").mkdir(parents=True)
    _ensure_project_lib_tables(tmp_path)
    assert "Custom.kicad_sym" in (tmp_path / "sym-lib-table").read_text(encoding="utf-8")
    assert "Custom.pretty" in (tmp_path / "fp-lib-table").read_text(encoding="utf-8")

    # 3. write_build_reports works with p1=None and drc.ok=False
    nl = Netlist.model_validate(
        {
            "project": "Demo",
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "role": "pullup",
                    "block": "power",
                }
            },
            "nets": [{"name": "GND", "connections": [{"ref": "R1", "pin": "1"}]}],
        }
    )
    p2 = Pipeline2Result(
        workspace=tmp_path,
        pcb_file=tmp_path / "Demo.kicad_pcb",
        dsn_file=tmp_path / "Demo.dsn",
        ses_file=tmp_path / "Demo.ses",
        placement=PlacementResult(placements={}, hpwl_mm=10.0, overlaps=0, out_of_bounds=0),
        routing_metrics={"summary": "1 unrouted"},
        ses_metrology=None,
        stitching_vias_added=4,
        drc=DrcReport(ok=False, violations_count=2, unconnected_count=1, raw_report_path=tmp_path / "drc.json"),
        gerber_files=[],
        drill_files=[],
        svg_preview=None,
    )
    r_json, r_md = write_build_reports(tmp_path, nl, None, p2)
    assert r_json.is_file()
    assert "DRC:** FAIL" in r_md.read_text(encoding="utf-8")
    assert (tmp_path / "docs" / "bringup.md").is_file()

    # 4. Builtin ESP32-S3-WROOM-1 override has tight courtyard and 0.3mm JLCPCB drills
    esp_fp = get_builtin_footprints_dir() / "RF_Module.pretty" / "ESP32-S3-WROOM-1.kicad_mod"
    assert esp_fp.is_file()
    esp_txt = esp_fp.read_text(encoding="utf-8")
    assert "(drill 0.2)" not in esp_txt
    assert "(drill 0.3)" in esp_txt
    assert "(start -9.75 -13.25)" in esp_txt
