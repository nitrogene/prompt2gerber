"""Tests for structured bring-up plan generation and the interactive SVG bring-up UI."""

from __future__ import annotations

import json
from pathlib import Path

from prompt2gerber.bringup import build_bringup_plan, write_bringup_guide
from prompt2gerber.bringup_ui import (
    load_bringup_state,
    render_bringup_html,
    save_bringup_results,
)
from prompt2gerber.schemas import BoardConstraints, Netlist


def _sample_netlist_and_constraints() -> tuple[Netlist, BoardConstraints]:
    netlist = Netlist.model_validate(
        {
            "project": "DemoBringup",
            "power_rails": {
                "VBUS": {"nominal_v": 5.0, "type": "input"},
                "VCC_3V3": {"nominal_v": 3.3, "type": "regulated"},
            },
            "components": {
                "TP_GND": {
                    "symbol": "Connector:TestPoint",
                    "footprint": "TestPoint:TestPoint_Pad_D1.5mm",
                    "role": "test_point",
                    "block": "power",
                },
                "TP_5V": {
                    "symbol": "Connector:TestPoint",
                    "footprint": "TestPoint:TestPoint_Pad_D1.5mm",
                    "role": "test_point",
                    "block": "power",
                },
                "TP_3V3": {
                    "symbol": "Connector:TestPoint",
                    "footprint": "TestPoint:TestPoint_Pad_D1.5mm",
                    "role": "test_point",
                    "block": "power",
                },
                "D1": {
                    "symbol": "Device:LED",
                    "footprint": "LED_SMD:LED_0603_1608Metric",
                    "value": "GREEN",
                    "role": "status_led",
                    "block": "ui",
                },
            },
            "nets": [
                {"name": "GND", "connections": [{"ref": "TP_GND", "pin": "1"}]},
                {"name": "VBUS", "connections": [{"ref": "TP_5V", "pin": "1"}]},
                {"name": "VCC_3V3", "connections": [{"ref": "TP_3V3", "pin": "1"}]},
            ],
        }
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "DemoBringup",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2},
            "differential_pairs": [],
        }
    )
    return netlist, constraints


def test_write_bringup_guide_emits_md_and_json(tmp_path: Path) -> None:
    netlist, constraints = _sample_netlist_and_constraints()
    md_path = write_bringup_guide(tmp_path, netlist, constraints)
    json_path = tmp_path / "docs" / "bringup.json"
    assert md_path.is_file()
    assert json_path.is_file()

    plan = json.loads(json_path.read_text(encoding="utf-8"))
    assert plan["project"] == "DemoBringup"
    phases = {s["phase"] for s in plan["steps"]}
    assert {"visual", "continuity", "isolation", "power_on", "functional"} <= phases
    assert build_bringup_plan(netlist, constraints)["steps"] == plan["steps"]


def test_load_bringup_state_resolves_pcb_pads_and_renders_html(tmp_path: Path) -> None:
    netlist, constraints = _sample_netlist_and_constraints()
    (tmp_path / "netlist.json").write_text(netlist.model_dump_json(indent=2), encoding="utf-8")
    (tmp_path / "constraints.json").write_text(
        constraints.model_dump_json(indent=2), encoding="utf-8"
    )
    write_bringup_guide(tmp_path, netlist, constraints)
    (tmp_path / "DemoBringup.kicad_pcb").write_text(
        """(kicad_pcb (version 20240108)
\t(footprint "TestPoint:TestPoint_Pad_D1.5mm"
\t\t(layer "F.Cu")
\t\t(at 10.0 12.0 0)
\t\t(property "Reference" "TP_5V")
\t\t(pad "1" smd circle (at 0 0) (size 1.5 1.5))
\t)
\t(footprint "TestPoint:TestPoint_Pad_D1.5mm"
\t\t(layer "B.Cu")
\t\t(at 20.0 12.0 0)
\t\t(property "Reference" "TP_GND")
\t\t(pad "1" smd circle (at 0 0) (size 1.5 1.5))
\t)
)
""",
        encoding="utf-8",
    )

    save_bringup_results(tmp_path, {"res-VBUS": {"status": "pass", "measured": "1.2k", "note": "ok"}})
    state = load_bringup_state(tmp_path)
    res_step = next(s for s in state["steps"] if s["id"] == "res-VBUS")
    assert res_step["probe_pos"]["x_mm"] == 10.0
    assert res_step["probe_pos"]["side"] == "top"
    assert res_step["probe_neg"]["x_mm"] == 20.0
    assert res_step["probe_neg"]["side"] == "bottom"
    assert state["results"]["res-VBUS"]["status"] == "pass"

    html = render_bringup_html(state)
    assert "pcbSvg" in html
    assert "Bottom (B.Cu mirrored)" in html
    assert "Probes on opposite sides!" in html
    assert "powerOffSafe" in html
