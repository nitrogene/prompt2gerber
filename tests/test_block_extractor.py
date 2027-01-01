"""Unit tests for expanded reference circuit blocks catalog and `.kicad_pcb` snippet extractor."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.engines.block_extractor import extract_block_from_pcb
from prompt2gerber.engines.blocks import expand_netlist_blocks
from prompt2gerber.schemas import BlockInstanceSpec, Netlist
from prompt2gerber.schemas.block_db import get_builtin_blocks_dir, load_block_db

runner = CliRunner()


def test_builtin_reference_blocks_catalog_and_expansion() -> None:
    """All 5 built-in blocks load cleanly, match `catalog.json`, and expand into valid netlists."""
    db = load_block_db()
    expected_ids = {
        "clock/crystal_osc",
        "interfaces/can_tja1051_tvs",
        "interfaces/usbc_esd",
        "power/ams1117_ldo",
        "power/tps54331_buck",
    }
    assert expected_ids <= set(db.keys())

    blocks_dir = get_builtin_blocks_dir()
    assert blocks_dir is not None
    catalog = json.loads((blocks_dir / "catalog.json").read_text(encoding="utf-8"))
    catalog_ids = {b["id"] for b in catalog["blocks"]}
    assert expected_ids <= catalog_ids

    # Expand all 4 new blocks in a single netlist
    nl = Netlist(
        project="MultiBlockDemo",
        blocks=[
            BlockInstanceSpec(
                id="LDO1",
                block="power/ams1117_ldo",
                ports={"VIN": "VBUS", "VOUT": "3V3", "GND": "GND"},
            ),
            BlockInstanceSpec(
                id="USB1",
                block="interfaces/usbc_esd",
                ports={"VBUS": "VBUS", "USB_DP": "USB_DP", "USB_DM": "USB_DM", "GND": "GND"},
            ),
            BlockInstanceSpec(
                id="XTAL1",
                block="clock/crystal_osc",
                ports={"XTAL_IN": "OSC_IN", "XTAL_OUT": "OSC_OUT", "GND": "GND"},
            ),
            BlockInstanceSpec(
                id="CAN1",
                block="interfaces/can_tja1051_tvs",
                ports={
                    "VCC_5V": "VBUS",
                    "VIO": "3V3",
                    "CAN_TX": "CAN_TX",
                    "CAN_RX": "CAN_RX",
                    "CANH": "CANH",
                    "CANL": "CANL",
                    "GND": "GND",
                },
            ),
        ],
    )
    expanded = expand_netlist_blocks(nl)
    assert expanded.errors == []
    assert "U1_LDO1" in expanded.netlist.components
    assert "U_ESD_USB1" in expanded.netlist.components
    assert "Y1_XTAL1" in expanded.netlist.components
    assert "D_TVS_CAN1" in expanded.netlist.components


def test_extract_block_from_pcb_and_cli_roundtrip(tmp_path: Path) -> None:
    """`extract_block_from_pcb` & `blocks extract` translate coords to anchor origin and reload cleanly."""
    pcb_path = tmp_path / "source.kicad_pcb"
    pcb_path.write_text(
        '(kicad_pcb\n'
        '  (version 20240108)\n'
        '  (net 0 "")\n'
        '  (net 1 "VIN")\n'
        '  (net 2 "VOUT")\n'
        '  (net 3 "GND")\n'
        '  (net 4 "UNRELATED")\n'
        '  (footprint "Package_TO_SOT_SMD:SOT-223-3_TabPin2" (layer "F.Cu") (at 20.0 15.0 0)\n'
        '    (property "Reference" "U2")\n'
        '    (property "Value" "AMS1117-3.3")\n'
        '  )\n'
        '  (footprint "Capacitor_SMD:C_0805_2012Metric" (layer "F.Cu") (at 15.0 15.0 90)\n'
        '    (property "Reference" "C3")\n'
        '    (property "Value" "10uF")\n'
        '  )\n'
        '  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (at 80.0 80.0 0)\n'
        '    (property "Reference" "R99")\n'
        '    (property "Value" "10k")\n'
        '  )\n'
        '  (segment (start 15.0 15.0) (end 18.0 15.0) (width 0.8) (layer "F.Cu") (net 1))\n'
        '  (segment (start 75.0 80.0) (end 80.0 80.0) (width 0.25) (layer "F.Cu") (net 4))\n'
        '  (via (at 16.0 16.0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 3))\n'
        ')\n',
        encoding="utf-8",
    )
    netlist_path = tmp_path / "netlist.json"
    netlist_path.write_text(
        json.dumps(
            {
                "project": "SrcBoard",
                "power_rails": {"VIN": {"type": "dc", "nominal_v": 5.0}},
                "components": {
                    "U2": {
                        "symbol": "Regulator_Linear:AMS1117-3.3",
                        "value": "AMS1117-3.3",
                        "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
                        "block": "power",
                        "mpn": "AMS1117-3.3",
                        "role": "ldo",
                    },
                    "C3": {
                        "symbol": "Device:C",
                        "value": "10uF",
                        "footprint": "Capacitor_SMD:C_0805_2012Metric",
                        "block": "power",
                        "role": "decoupling",
                    },
                    "R99": {
                        "symbol": "Device:R",
                        "value": "10k",
                        "footprint": "Resistor_SMD:R_0603_1608Metric",
                        "block": "other",
                        "role": "resistor",
                    },
                },
                "nets": [
                    {"name": "VIN", "connections": [{"ref": "U2", "pin": "3"}, {"ref": "C3", "pin": "1"}]},
                    {"name": "VOUT", "connections": [{"ref": "U2", "pin": "2"}, {"ref": "R99", "pin": "1"}]},
                    {"name": "GND", "connections": [{"ref": "U2", "pin": "1"}, {"ref": "C3", "pin": "2"}]},
                ],
            }
        ),
        encoding="utf-8",
    )

    dest = tmp_path / "libs" / "blocks"
    res = extract_block_from_pcb(
        pcb_path,
        refs=["U2", "C3"],
        block_id="power/extracted_ldo",
        dest_dir=dest,
        netlist_path=netlist_path,
    )
    assert res.block_id == "power/extracted_ldo"
    assert res.components_count == 2
    assert res.segments_count == 1
    assert res.vias_count == 1
    assert set(res.ports) == {"VIN", "VOUT", "GND"}

    # Verify coordinates translated relative to U2 (20, 15) -> (0, 0) and C3 -> (-5, 0)
    out_pcb_text = Path(res.pcb_file).read_text(encoding="utf-8")
    assert "(at 0 0 0)" in out_pcb_text
    assert "(at -5 0 90)" in out_pcb_text
    assert "(start -5 0) (end -2 0)" in out_pcb_text
    assert "(locked yes)" in out_pcb_text

    # Reload via load_block_db
    reloaded = load_block_db(blocks_dir=dest)
    assert "power/extracted_ldo" in reloaded
    assert reloaded["power/extracted_ldo"].reviewed_by_human is False

    # CLI smoke test
    cli_res = runner.invoke(
        app,
        [
            "blocks",
            "extract",
            str(pcb_path),
            "--refs",
            "U2,C3",
            "--id",
            "power/cli_ldo",
            "--netlist",
            str(netlist_path),
            "--dest",
            str(dest),
            "--json",
        ],
    )
    assert cli_res.exit_code == 0
    payload = json.loads(cli_res.stdout)
    assert payload["block_id"] == "power/cli_ldo"
    assert payload["segments_count"] == 1
