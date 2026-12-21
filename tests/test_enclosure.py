"""Unit and CLI tests for 3D enclosure generation and interactive fit viewer."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.enclosure_ui import render_enclosure_ui_html
from prompt2gerber.engines.enclosure import build_enclosure
from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot, ComponentGeometry
from prompt2gerber.schemas import BoardConstraints

runner = CliRunner()


def test_build_enclosure_generates_stl_and_scad(tmp_path: Path) -> None:
    """`build_enclosure` emits watertight binary STLs, OpenSCAD source, and edge cutouts."""
    constraints = BoardConstraints.model_validate(
        {
            "project": "DemoBox",
            "board": {
                "width_mm": 60.0,
                "height_mm": 40.0,
                "layers": 2,
                "mounting_holes": [
                    {"x_mm": 4.0, "y_mm": 4.0, "diameter_mm": 3.2},
                    {"x_mm": 56.0, "y_mm": 36.0, "diameter_mm": 3.2},
                ],
            },
            "anchors": {
                "J1": {"x_mm": 30.0, "y_mm": 38.0, "rot_deg": 0.0, "side": "top", "edge_flush": "bottom"},
                "U1": {"x_mm": 30.0, "y_mm": 10.0, "rot_deg": 0.0, "side": "top", "edge_flush": "top"},
            },
        }
    )
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-19T00:00:00Z",
        components_count=2,
        pads_count=0,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 60.0, "height_mm": 40.0},
        components={
            "J1": ComponentGeometry("J1", "J1", "Connector_USB:USB_C_Receptacle", 30.0, 38.0, 0.0, 1, True),
            "U1": ComponentGeometry("U1", "U1", "RF_Module:ESP32-S3-WROOM-1", 30.0, 10.0, 0.0, 1, True),
        },
        nets={},
    )
    res = build_enclosure(tmp_path, constraints, snap)
    assert res.bottom_stl.is_file()
    assert res.top_stl.is_file()
    assert res.scad_file.is_file()
    # J1 gets a USB-C cutout, U1 (ESP32 RF module) does not get an open wall slot
    assert [c.ref for c in res.cutouts] == ["J1"]

    for stl_path in (res.bottom_stl, res.top_stl):
        raw = stl_path.read_bytes()
        assert len(raw) > 84
        tri_count = struct.unpack("<I", raw[80:84])[0]
        assert tri_count > 12
        assert len(raw) == 84 + tri_count * 50


def test_enclosure_cli_build_and_ui_html(tmp_path: Path) -> None:
    """`prompt2gerber enclosure build` and `render_enclosure_ui_html` work end-to-end."""
    (tmp_path / "netlist.json").write_text(
        json.dumps(
            {
                "project": "BoxDemo",
                "components": {
                    "R1": {
                        "symbol": "Device:R",
                        "footprint": "Resistor_SMD:R_0603_1608Metric",
                        "value": "10k",
                        "role": "pullup",
                        "block": "main",
                    }
                },
                "nets": [{"name": "GND", "connections": [{"ref": "R1", "pin": "1"}]}],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "constraints.json").write_text(
        json.dumps(
            {
                "project": "BoxDemo",
                "board": {"width_mm": 50.0, "height_mm": 30.0, "layers": 2},
                "anchors": {
                    "J1": {"x_mm": 25.0, "y_mm": 28.0, "rot_deg": 0.0, "side": "top", "edge_flush": "bottom"}
                },
            }
        ),
        encoding="utf-8",
    )
    res = runner.invoke(app, ["enclosure", "build", str(tmp_path)])
    assert res.exit_code == 0, res.stdout
    assert "enclosure_bottom.stl" in res.stdout
    assert "prompt2gerber enclosure ui ." in res.stdout

    html = render_enclosure_ui_html(
        {"project": "BoxDemo", "board_width_mm": 50.0, "board_height_mm": 30.0, "cutouts": [], "has_glb": True}
    )
    assert "Compact" in html
    assert "Exploded" in html
    assert "enclosure_top.stl" in html
    assert "pcb_preview.glb" in html


def test_build_enclosure_with_top_display_cutout(tmp_path: Path) -> None:
    """`top_cutouts` punches a rectangular opening through the top lid STL and OpenSCAD source."""
    constraints = BoardConstraints.model_validate(
        {
            "project": "DisplayBox",
            "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 2},
            "top_cutouts": [
                {"name": "oled_window", "x_mm": 15.0, "y_mm": 10.0, "width_mm": 30.0, "height_mm": 15.0}
            ],
        }
    )
    res_no_cut = build_enclosure(
        tmp_path / "plain",
        BoardConstraints.model_validate(
            {"project": "DisplayBox", "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 2}}
        ),
    )
    res_cut = build_enclosure(tmp_path / "cut", constraints)
    assert [tc.name for tc in res_cut.top_cutouts] == ["oled_window"]

    tri_plain = struct.unpack("<I", res_no_cut.top_stl.read_bytes()[80:84])[0]
    tri_cut = struct.unpack("<I", res_cut.top_stl.read_bytes()[80:84])[0]
    # Splitting the lid around 1 opening turns 1 plate box (12 tris) into 8 strip boxes (96 tris)
    assert tri_cut == tri_plain + (8 - 1) * 12

    scad = res_cut.scad_file.read_text(encoding="utf-8")
    assert "module top_cutouts()" in scad
    assert "oled_window" in scad
    assert "difference() { union()" in scad
