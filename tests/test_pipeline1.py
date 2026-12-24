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


def test_group_rules_warns_on_missing_test_point_and_passes_when_present() -> None:
    """Group rules warn when a power/GND rail lacks a test point and clear once `TP_*` is added."""
    base = {
        "project": "TPDemo",
        "version": "0.1.0",
        "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "input"}},
        "components": {
            "R1": {
                "symbol": "Device:R",
                "footprint": "Resistor_SMD:R_0603_1608Metric",
                "block": "io",
                "role": "resistor",
            }
        },
        "nets": [
            {"name": "VCC_3V3", "connections": [{"ref": "R1", "pin": "1"}]},
            {"name": "GND", "connections": [{"ref": "R1", "pin": "2"}]},
        ],
    }
    report_missing = validate_component_groups(Netlist.model_validate(base))
    tp_msgs = [w.message for w in report_missing.warnings if w.rule == "missing_test_point"]
    assert any("'VCC_3V3'" in m for m in tp_msgs)
    assert any("'GND'" in m for m in tp_msgs)

    base["components"]["TP_3V3"] = {
        "symbol": "Connector:TestPoint",
        "footprint": "TestPoint:TestPoint_Pad_D1.5mm",
        "block": "io",
        "role": "test_point",
    }
    base["components"]["TP_GND"] = {
        "symbol": "Connector:TestPoint",
        "footprint": "TestPoint:TestPoint_Pad_D1.5mm",
        "block": "io",
        "role": "test_point",
    }
    base["nets"][0]["connections"].append({"ref": "TP_3V3", "pin": "1"})
    base["nets"][1]["connections"].append({"ref": "TP_GND", "pin": "1"})

    report_ok = validate_component_groups(Netlist.model_validate(base))
    assert not any(w.rule == "missing_test_point" for w in report_ok.warnings)


def test_write_hierarchical_schematic_creates_block_sheets_and_gnd_bus(tmp_path: Path) -> None:
    """`write_hierarchical_schematic` emits root + per-block sub-sheets with top rail and bottom GND bus."""
    from prompt2gerber.kicad.sch_layout import write_hierarchical_schematic

    sym_dir = tmp_path / "symbols"
    sym_dir.mkdir()
    (sym_dir / "Device.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "R"\n'
        '    (symbol "R_1_1"\n'
        '      (pin passive line (at 0 3.81 270) (length 1.27)\n'
        '        (name "~" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin passive line (at 0 -3.81 90) (length 1.27)\n'
        '        (name "~" (effects (font (size 1.27 1.27))))\n'
        '        (number "2" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    (sym_dir / "power.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "PWR_FLAG"\n'
        '    (symbol "PWR_FLAG_0_1"\n'
        '      (pin power_out line (at 0 0 90) (length 0)\n'
        '        (name "pwr" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )

    nl = Netlist.model_validate(
        {
            "project": "HierDemo",
            "version": "0.1.0",
            "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "input"}},
            "functional_blocks": {
                "pwr": {"title": "Power", "description": "Input rail", "components": ["R1"]},
                "io": {"title": "IO", "description": "Output pullup", "components": ["R2", "R3"]},
            },
            "components": {
                "R1": {"symbol": "Device:R", "footprint": "R_0603", "block": "pwr", "role": "input"},
                "R2": {"symbol": "Device:R", "footprint": "R_0603", "block": "io", "role": "output"},
                "R3": {"symbol": "Device:R", "footprint": "R_0603", "block": "io", "role": "output"},
            },
            "nets": [
                {"name": "VCC_3V3", "connections": [{"ref": "R1", "pin": "1"}]},
                {"name": "SIG_BUS", "connections": [{"ref": "R1", "pin": "2"}, {"ref": "R2", "pin": "1"}, {"ref": "R3", "pin": "1"}]},
                {"name": "GND", "connections": [{"ref": "R2", "pin": "2"}, {"ref": "R3", "pin": "2"}]},
            ],
        }
    )

    root_sch = tmp_path / "HierDemo.kicad_sch"
    files = write_hierarchical_schematic(nl, root_sch, sym_dir)
    assert len(files) == 3
    assert (tmp_path / "HierDemo_pwr.kicad_sch").is_file()
    assert (tmp_path / "HierDemo_io.kicad_sch").is_file()

    root_txt = root_sch.read_text(encoding="utf-8")
    assert '(sheet (at ' in root_txt
    assert 'HierDemo_pwr.kicad_sch' in root_txt
    assert '(pin "SIG_BUS" bidirectional' in root_txt

    io_txt = (tmp_path / "HierDemo_io.kicad_sch").read_text(encoding="utf-8")
    assert '(hierarchical_label "SIG_BUS"' in io_txt
    assert '(global_label "GND"' in io_txt
    assert '(junction (at ' in io_txt


def test_write_hierarchical_schematic_expands_multi_unit_symbols(tmp_path: Path) -> None:
    """Multi-unit symbols (direct and via `extends`) place one `(symbol ... (unit U))` per unit."""
    import re

    from prompt2gerber.kicad.sch_layout import write_hierarchical_schematic

    sym_dir = tmp_path / "symbols"
    sym_dir.mkdir()
    (sym_dir / "Isolator.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "TLP291-4"\n'
        '    (symbol "TLP291-4_0_1"\n'
        '      (rectangle (start -5.08 5.08) (end 5.08 -5.08))\n'
        '    )\n'
        '    (symbol "TLP291-4_1_1"\n'
        '      (pin passive line (at -7.62 2.54 0) (length 2.54)\n'
        '        (name "A" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin passive line (at 7.62 2.54 180) (length 2.54)\n'
        '        (name "C" (effects (font (size 1.27 1.27))))\n'
        '        (number "16" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '    (symbol "TLP291-4_2_1"\n'
        '      (pin passive line (at -7.62 2.54 0) (length 2.54)\n'
        '        (name "A" (effects (font (size 1.27 1.27))))\n'
        '        (number "3" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin passive line (at 7.62 2.54 180) (length 2.54)\n'
        '        (name "C" (effects (font (size 1.27 1.27))))\n'
        '        (number "14" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    (sym_dir / "Amplifier_Operational.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "LM2902"\n'
        '    (symbol "LM2902_1_1"\n'
        '      (pin input line (at -7.62 2.54 0) (length 2.54)\n'
        '        (name "+" (effects (font (size 1.27 1.27))))\n'
        '        (number "3" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin output line (at 7.62 0 180) (length 2.54)\n'
        '        (name "~" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '    (symbol "LM2902_2_1"\n'
        '      (pin input line (at -7.62 2.54 0) (length 2.54)\n'
        '        (name "+" (effects (font (size 1.27 1.27))))\n'
        '        (number "5" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin output line (at 7.62 0 180) (length 2.54)\n'
        '        (name "~" (effects (font (size 1.27 1.27))))\n'
        '        (number "7" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '    (symbol "LM2902_3_1"\n'
        '      (pin power_in line (at -2.54 7.62 270) (length 2.54)\n'
        '        (name "V+" (effects (font (size 1.27 1.27))))\n'
        '        (number "4" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin power_in line (at -2.54 -7.62 90) (length 2.54)\n'
        '        (name "V-" (effects (font (size 1.27 1.27))))\n'
        '        (number "11" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        '  (symbol "MCP6004"\n'
        '    (extends "LM2902")\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    (sym_dir / "power.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "PWR_FLAG"\n'
        '    (symbol "PWR_FLAG_0_1"\n'
        '      (pin power_out line (at 0 0 90) (length 0)\n'
        '        (name "pwr" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )

    nl = Netlist.model_validate(
        {
            "project": "MultiUnitDemo",
            "version": "0.1.0",
            "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "input"}},
            "functional_blocks": {
                "iso": {"title": "Iso", "description": "Multi-unit check", "components": ["U1", "U2"]},
            },
            "components": {
                "U1": {"symbol": "Isolator:TLP291-4", "footprint": "SO-16", "block": "iso", "role": "ic"},
                "U2": {
                    "symbol": "Amplifier_Operational:MCP6004",
                    "footprint": "SOIC-14",
                    "block": "iso",
                    "role": "ic",
                },
            },
            "nets": [
                {"name": "VCC_3V3", "connections": [{"ref": "U2", "pin": "4"}]},
                {"name": "GND", "connections": [{"ref": "U2", "pin": "11"}]},
                {"name": "SIG1", "connections": [{"ref": "U1", "pin": "1"}, {"ref": "U2", "pin": "3"}]},
                {"name": "SIG2", "connections": [{"ref": "U1", "pin": "16"}, {"ref": "U2", "pin": "1"}]},
                {"name": "SIG3", "connections": [{"ref": "U1", "pin": "3"}, {"ref": "U2", "pin": "5"}]},
                {"name": "SIG4", "connections": [{"ref": "U1", "pin": "14"}, {"ref": "U2", "pin": "7"}]},
            ],
        }
    )

    root_sch = tmp_path / "MultiUnitDemo.kicad_sch"
    write_hierarchical_schematic(nl, root_sch, sym_dir)
    sub_txt = (tmp_path / "MultiUnitDemo_iso.kicad_sch").read_text(encoding="utf-8")

    # Expect 2 units for TLP291-4 and 3 units (2 op-amp + 1 power) for MCP6004 at distinct coordinates.
    placed = re.findall(
        r'\(symbol \(lib_id "([^"]+)"\) \(at ([-0-9.]+) ([-0-9.]+) 0\) \(unit (\d+)\)',
        sub_txt,
    )
    assert [(lib, int(u)) for lib, _x, _y, u in placed] == [
        ("Isolator:TLP291-4", 1),
        ("Isolator:TLP291-4", 2),
        ("Amplifier_Operational:MCP6004", 1),
        ("Amplifier_Operational:MCP6004", 2),
        ("Amplifier_Operational:MCP6004", 3),
    ]
    coords = {(float(x), float(y)) for _lib, x, y, _u in placed}
    assert len(coords) == 5

    # Instance blocks carry matching unit numbers and each placed unit only lists its own pins.
    sym_blocks = re.findall(r'  \(symbol \(lib_id ".*?\n  \)', sub_txt, re.DOTALL)
    assert len(sym_blocks) == 5
    unit_pins_seen = [re.findall(r'\(pin "([^"]+)"', blk) for blk in sym_blocks]
    assert unit_pins_seen == [
        ["1", "16"],
        ["14", "3"],
        ["1", "3"],
        ["5", "7"],
        ["11", "4"],
    ]
    assert '(reference "U1")\n          (unit 1)' in sub_txt
    assert '(reference "U1")\n          (unit 2)' in sub_txt
    assert '(reference "U2")\n          (unit 3)' in sub_txt


def test_is_ground_net_name_and_root_pwr_flag_for_isolated_grounds(tmp_path: Path) -> None:
    """Isolated ground nets (`GND_ISO`, `GND2`) get `PWR_FLAG` on the root schematic sheet."""
    from prompt2gerber.kicad.sch_layout import is_ground_net_name, write_hierarchical_schematic

    assert is_ground_net_name("GND")
    assert is_ground_net_name("GND_ISO")
    assert is_ground_net_name("AGND")
    assert is_ground_net_name("GND2")
    assert not is_ground_net_name("GNDSIG")
    assert not is_ground_net_name("VCC_3V3")

    sym_dir = tmp_path / "symbols"
    sym_dir.mkdir()
    (sym_dir / "Device.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "R"\n'
        '    (symbol "R_1_1"\n'
        '      (pin passive line (at 0 3.81 270) (length 1.27)\n'
        '        (name "~" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin passive line (at 0 -3.81 90) (length 1.27)\n'
        '        (name "~" (effects (font (size 1.27 1.27))))\n'
        '        (number "2" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    (sym_dir / "power.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "PWR_FLAG"\n'
        '    (symbol "PWR_FLAG_0_1"\n'
        '      (pin power_out line (at 0 0 90) (length 0)\n'
        '        (name "pwr" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )

    nl = Netlist.model_validate(
        {
            "project": "IsoGndDemo",
            "version": "0.1.0",
            "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "input"}},
            "functional_blocks": {
                "rs485": {"title": "RS485", "description": "Isolated", "components": ["R1"]},
            },
            "components": {
                "R1": {"symbol": "Device:R", "footprint": "R_0603", "block": "rs485", "role": "resistor"},
            },
            "nets": [
                {"name": "GND_ISO", "connections": [{"ref": "R1", "pin": "1"}]},
                {"name": "GND2", "connections": [{"ref": "R1", "pin": "2"}]},
            ],
        }
    )

    root_sch = tmp_path / "IsoGndDemo.kicad_sch"
    write_hierarchical_schematic(nl, root_sch, sym_dir)
    root_txt = root_sch.read_text(encoding="utf-8")
    assert '(global_label "GND_ISO"' in root_txt
    assert '(global_label "GND2"' in root_txt
