"""Unit tests for Pydantic schemas (`netlist.json`, `constraints.json`, `manifest.json`)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from prompt2gerber.schemas import BoardConstraints, Netlist, PcbManifest


def _sample_netlist_payload() -> dict:
    return {
        "project": "DemoBoard",
        "version": "0.1.0",
        "power_rails": {
            "VCC_3V3": {"nominal_v": 3.3, "type": "buck_output", "noise_sensitive": True},
        },
        "functional_blocks": {
            "mcu": {
                "title": "Microcontroller",
                "description": "Core MCU and decoupling",
                "components": ["U1", "C1"],
            }
        },
        "components": {
            "U1": {
                "symbol": "MCU_ST_STM32F0:STM32F030F4Px",
                "footprint": "Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm",
                "mpn": "STM32F030F4P6",
                "block": "mcu",
                "role": "mcu",
            },
            "C1": {
                "symbol": "Device:C",
                "footprint": "Capacitor_SMD:C_0603_1608Metric",
                "value": "100nF",
                "block": "mcu",
                "role": "decoupling",
            },
        },
        "nets": [
            {
                "name": "VCC_3V3",
                "connections": [
                    {"ref": "U1", "pin": "VDD"},
                    {"ref": "C1", "pin": "1"},
                ],
                "net_class": "power",
            },
            {
                "name": "GND",
                "connections": [
                    {"ref": "U1", "pin": "VSS"},
                    {"ref": "C1", "pin": "2"},
                ],
            },
        ],
        "board_hints": {
            "width_mm": 50.0,
            "height_mm": 40.0,
            "layers": 4,
            "mounting_holes": [{"diameter_mm": 2.2, "placement": "corners"}],
            "edge_preferences": {"U1": "center"},
        },
    }


def test_netlist_valid_payload() -> None:
    """Valid MCU + passive netlist with board hints parses cleanly."""
    nl = Netlist.model_validate(_sample_netlist_payload())
    assert nl.project == "DemoBoard"
    assert nl.board_hints is not None
    assert nl.board_hints.layers == 4
    assert len(nl.nets) == 2


def test_netlist_rejects_unknown_component_in_net() -> None:
    """Net referencing an undeclared designator fails validation."""
    payload = _sample_netlist_payload()
    payload["nets"][0]["connections"].append({"ref": "R99", "pin": "1"})

    with pytest.raises(ValidationError, match="unknown component 'R99'"):
        Netlist.model_validate(payload)


def test_netlist_rejects_unknown_block_on_component() -> None:
    """Component referencing an undeclared functional block fails validation."""
    payload = _sample_netlist_payload()
    payload["components"]["C1"]["block"] = "nonexistent"

    with pytest.raises(ValidationError, match="unknown functional block 'nonexistent'"):
        Netlist.model_validate(payload)


def test_constraints_and_manifest_schemas() -> None:
    """`BoardConstraints` and `PcbManifest` validate and export JSON Schemas."""
    constraints = BoardConstraints.model_validate(
        {
            "project": "DemoBoard",
            "version": "0.1.0",
            "board": {"width_mm": 50.0, "height_mm": 40.0, "layers": 4},
            "anchors": {"J1": {"x_mm": 5.0, "y_mm": 20.0, "rot_deg": 0.0}},
            "plane_nets": ["GND"],
        }
    )
    manifest = PcbManifest.model_validate(
        {
            "project": "DemoBoard",
            "version": "0.1.0",
            "packages": {"0603": {"width_mm": 1.6, "length_mm": 0.8, "courtyard_margin_mm": 0.25}},
            "components": {"C1": {"package": "0603"}},
        }
    )

    assert constraints.board.layers == 4
    assert manifest.packages["0603"].width_mm == 1.6
    assert "properties" in Netlist.model_json_schema()
    assert "properties" in BoardConstraints.model_json_schema()
    assert "properties" in PcbManifest.model_json_schema()
