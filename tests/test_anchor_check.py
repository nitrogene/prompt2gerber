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


def test_dfm_001_enforces_declared_edge_clearance_and_relaxes_edge_flush(tmp_path: Path) -> None:
    """I1: `dfm-001` enforces `edge_clearance_mm` for regular anchors, relaxed for `edge_flush`."""
    pad_mod = """(footprint "SinglePad"
\t(pad "1" smd rect (at 0 0) (size 1 1))
)
"""
    netlist_dict = {
        "project": "EdgeClearanceTest",
        "components": {
            "U1": {
                "symbol": "Device:R",
                "footprint": "Local:SinglePad",
                "role": "ic",
                "block": "core",
            },
            "J1": {
                "symbol": "Connector:Conn",
                "footprint": "Local:SinglePad",
                "role": "connector",
                "block": "io",
            },
        },
        "nets": [
            {"name": "SIG1", "connections": [{"ref": "U1", "pin": "1"}, {"ref": "J1", "pin": "1"}]}
        ],
    }
    # U1 pad edge is at y = 0.6 - 0.5 = 0.1 mm (< 0.5 mm declared edge_clearance_mm) -> MUST flag dfm-001
    # J1 has edge_flush="top" and pad edge at y = 0.6 - 0.5 = 0.1 mm (>= 0.05 mm) -> MUST NOT flag dfm-001
    constraints_dict = {
        "project": "EdgeClearanceTest",
        "board": {
            "width_mm": 40.0,
            "height_mm": 30.0,
            "layers": 2,
            "edge_clearance_mm": 0.5,
        },
        "anchors": {
            "U1": {"x_mm": 10.0, "y_mm": 0.6, "rot_deg": 0.0},
            "J1": {"x_mm": 20.0, "y_mm": 0.6, "rot_deg": 0.0, "edge_flush": "top"},
        },
    }
    ws, netlist = _write_workspace(tmp_path, netlist_dict, constraints_dict, {"SinglePad": pad_mod})
    with patch("prompt2gerber.kicad.anchor_check.find_kicad_cli", return_value=None):
        issues = check_constraints_preflight(ws, netlist)

    dfm_001 = [i for i in issues if i.rule == "dfm-001"]
    assert len(dfm_001) == 1
    assert "anchor 'U1'" in dfm_001[0].message
    assert "0.10mm (< 0.50mm)" in dfm_001[0].message
    assert "0.40mm" in dfm_001[0].message


def test_dfm_001_polygon_exact_rotated_pad_clearance(tmp_path: Path) -> None:
    """M3: elongated pad parallel to polygon edge must not trigger false-positive `dfm-001`."""
    elongated_mod = """(footprint "Elongated"
\t(pad "1" smd rect (at 0 0) (size 4.0 0.6))
)
"""
    netlist_dict = {
        "project": "PolyPadTest",
        "components": {
            "U_OK": {
                "symbol": "Device:R",
                "footprint": "Local:Elongated",
                "role": "ic",
                "block": "core",
            },
            "U_ROT": {
                "symbol": "Device:R",
                "footprint": "Local:Elongated",
                "role": "ic",
                "block": "core",
            },
        },
        "nets": [
            {
                "name": "SIG1",
                "connections": [{"ref": "U_OK", "pin": "1"}, {"ref": "U_ROT", "pin": "1"}],
            }
        ],
    }
    # Rectangular polygon 40x30:
    # U_OK at y=1.0, rot=0 -> pad extends y in [0.7, 1.3], clearance to y=0 edge is 0.7mm >= 0.5mm -> OK
    # U_ROT at y=1.0, rot=90 -> pad extends y in [-1.0, 3.0], overhangs edge by 1.0mm -> dfm-001
    constraints_dict = {
        "project": "PolyPadTest",
        "board": {
            "width_mm": 40.0,
            "height_mm": 30.0,
            "layers": 2,
            "edge_clearance_mm": 0.5,
            "outline_polygon_mm": [[0.0, 0.0], [40.0, 0.0], [40.0, 30.0], [0.0, 30.0]],
        },
        "anchors": {
            "U_OK": {"x_mm": 10.0, "y_mm": 1.0, "rot_deg": 0.0},
            "U_ROT": {"x_mm": 25.0, "y_mm": 1.0, "rot_deg": 90.0},
        },
    }
    ws, netlist = _write_workspace(
        tmp_path, netlist_dict, constraints_dict, {"Elongated": elongated_mod}
    )
    with patch("prompt2gerber.kicad.anchor_check.find_kicad_cli", return_value=None):
        issues = check_constraints_preflight(ws, netlist)

    dfm_001 = [i for i in issues if i.rule == "dfm-001"]
    assert len(dfm_001) == 1
    assert "anchor 'U_ROT'" in dfm_001[0].message
    assert not any("anchor 'U_OK'" in i.message for i in dfm_001)

