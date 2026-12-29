"""Unit tests for pure-Python `constraints.json` / `netlist.json` pre-flight checks (`anchor_check.py`)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from prompt2gerber.kicad.anchor_check import (
    _parse_kicad_mod_keepouts,
    check_constraints_preflight,
)
from prompt2gerber.schemas import Netlist


def _write_workspace(
    tmp_path: Path,
    netlist_dict: dict,
    constraints_dict: dict,
    footprints: dict[str, str],
) -> tuple[Path, Netlist]:
    fp_dir = tmp_path / "libs" / "footprints" / "Local.pretty"
    fp_dir.mkdir(parents=True, exist_ok=True)
    for name, content in footprints.items():
        (fp_dir / f"{name}.kicad_mod").write_text(content, encoding="utf-8")
    (tmp_path / "constraints.json").write_text(json.dumps(constraints_dict), encoding="utf-8")
    netlist = Netlist.model_validate(netlist_dict)
    (tmp_path / "netlist.json").write_text(netlist.model_dump_json(), encoding="utf-8")
    return tmp_path, netlist


def test_parse_kicad_mod_keepouts_linear_time(tmp_path: Path) -> None:
    mod = tmp_path / "RF.kicad_mod"
    mod.write_text(
        """(footprint "RF"
\t(zone
\t\t(keepout (tracks not_allowed) (vias not_allowed) (footprints not_allowed))
\t\t(polygon (pts (xy -5 -2) (xy 5 -2) (xy 5 -10) (xy -5 -10)))
\t)
)
""",
        encoding="utf-8",
    )
    polys = _parse_kicad_mod_keepouts(mod)
    assert polys == [[[-5.0, -2.0], [5.0, -2.0], [5.0, -10.0], [-5.0, -10.0]]]


def test_preflight_catches_edge_overlap_keepout_and_cross_refs(tmp_path: Path) -> None:
    conn_mod = """(footprint "Conn"
\t(pad "1" smd rect (at -2 0) (size 2 2))
\t(pad "SH" smd rect (at 0 -1.5) (size 2 2))
\t(zone
\t\t(keepout (tracks not_allowed) (vias not_allowed) (footprints not_allowed))
\t\t(polygon (pts (xy -4 -12) (xy 4 -12) (xy 4 -2) (xy -4 -2)))
\t)
)
"""
    netlist_dict = {
        "project": "PreCheck",
        "components": {
            "J1": {
                "symbol": "Connector:Conn",
                "footprint": "Local:Conn",
                "role": "connector",
                "block": "io",
            },
            "J2": {
                "symbol": "Connector:Conn",
                "footprint": "Local:Conn",
                "role": "connector",
                "block": "io",
            },
            "U1": {
                "symbol": "MCU:Test",
                "footprint": "Package_QFP:TQFP-44_10x10mm_P0.5mm",
                "role": "mcu",
                "block": "core",
            },
        },
        "nets": [
            {"name": "SIG1", "connections": [{"ref": "J1", "pin": "1"}, {"ref": "J1", "pin": "99"}]},
        ],
    }
    constraints_dict = {
        "project": "PreCheck",
        "board": {
            "width_mm": 40.0,
            "height_mm": 30.0,
            "layers": 4,
            "edge_clearance_mm": 0.5,
            "mounting_holes": [{"x_mm": 20.0, "y_mm": 6.0, "diameter_mm": 3.2}],
        },
        "plane_nets": ["MISSING_GND"],
        "net_classes": {
            "Default": {"track_width_mm": 0.25, "clearance_mm": 0.2},
            "POWER": {"track_width_mm": 0.4, "clearance_mm": 0.2},
        },
        "anchors": {
            "J1": {"x_mm": 20.0, "y_mm": 2.0, "rot_deg": 0.0, "edge_flush": "bottom"},
            "J2": {"x_mm": 20.5, "y_mm": 2.0, "rot_deg": 0.0},
            "GHOST": {"x_mm": 10.0, "y_mm": 10.0, "rot_deg": 0.0},
        },
    }
    ws, netlist = _write_workspace(tmp_path, netlist_dict, constraints_dict, {"Conn": conn_mod})
    with patch("prompt2gerber.kicad.anchor_check.find_kicad_cli", return_value=None):
        issues = check_constraints_preflight(ws, netlist)

    rules = {i.rule for i in issues}
    messages = "\n".join(i.message for i in issues)
    assert "dfm-001" in rules
    assert "inset anchor from Edge.Cuts by >=" in messages
    assert "dfm-002" in rules
    assert "dfm-003" in rules
    assert "rules-001" in rules
    assert "MISSING_GND" in messages
    assert "GHOST" in messages
    assert "J1.99" in messages
    assert "bga-004" in rules
    assert "fine_pitch_power_too_wide" in messages
