"""Unit tests for Pipeline 1 (group rules, SKiDL/ERC orchestration, and buck compensation)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from prompt2gerber.engines.analog import design_closed_form, evaluate_stability
from prompt2gerber.engines.group_rules import validate_component_groups
from prompt2gerber.kicad.sch_compiler import ErcReport
from prompt2gerber.pipeline1 import run_pipeline1
from prompt2gerber.scaffolder import scaffold_project
from prompt2gerber.schemas import Netlist


def test_group_rules_detects_missing_decoupling_and_overvoltage() -> None:
    """Group rules catch missing IC decoupling, missing I2C pull-up, and DB overvoltage."""
    nl = Netlist.model_validate(
        {
            "project": "Test",
            "version": "0.1.0",
            "power_rails": {"VDD_5V": {"nominal_v": 5.0, "type": "buck"}},
            "components": {
                "U1": {
                    "symbol": "RF_Module:ESP32-S3-WROOM-1",
                    "footprint": "RF_Module:ESP32-S3-WROOM-1",
                    "mpn": "ESP32-S3-WROOM-1-N16R2",
                    "block": "mcu",
                    "role": "mcu",
                },
                "U2": {
                    "symbol": "Sensor:BME280",
                    "footprint": "Package_LGA:Bosch_LGA-8",
                    "block": "sensor",
                    "role": "ic",
                },
            },
            "nets": [
                {
                    "name": "VDD_5V",
                    "connections": [{"ref": "U1", "pin": "2"}, {"ref": "U2", "pin": "8"}],
                },
                {
                    "name": "I2C_SDA",
                    "connections": [{"ref": "U1", "pin": "8"}, {"ref": "U2", "pin": "3"}],
                },
            ],
        }
    )

    report = validate_component_groups(nl)
    assert report.ok is False
    error_rules = {e.rule for e in report.errors}
    warn_rules = {w.rule for w in report.warnings}
    assert "component_overvoltage" in error_rules
    assert "missing_decoupling" in warn_rules
    assert "i2c_pullup" in warn_rules


def test_run_pipeline1_orchestration_mocked(tmp_path: Path) -> None:
    """`run_pipeline1` validates `netlist.json` and calls `compile_netlist_to_schematic`."""
    ws, _ = scaffold_project(tmp_path / "SchDemo", agent="antigravity")
    fake_erc = ErcReport(ok=True, errors_count=0, warnings_count=0)

    with patch(
        "prompt2gerber.pipeline1.compile_netlist_to_schematic",
        return_value=(ws / "SchDemo.net", ws / "SchDemo.kicad_sch", fake_erc),
    ):
        res = run_pipeline1(ws)

    assert res.group_report.ok is True
    assert res.erc.ok is True
    assert res.sch_file.name == "SchDemo.kicad_sch"


def test_tps54331_buck_compensation() -> None:
    """Closed-form TPS54331 compensation achieves positive phase margin near target Fco."""
    res = design_closed_form(vout=5.0, cout_effective=15.0e-6, io_max=0.6, fco=20.0e3, phase_margin_deg=65.0)
    fco, pm, gm = evaluate_stability(res.rz_e96, res.cz_e96, res.cp_e96, cout=15.0e-6, io=0.6, vout=5.0)
    assert 15.0e3 <= fco <= 25.0e3
    assert pm >= 55.0
    assert gm > 5.0
