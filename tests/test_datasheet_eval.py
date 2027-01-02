"""Unit tests for Lot 4: `netlist.json` reference_circuits compliance & 12-component evaluation benchmark."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from prompt2gerber.datasheet_eval import build_builtin_eval_cases, run_datasheet_eval
from prompt2gerber.engines.group_rules import (
    check_reference_circuit_compliance,
    validate_component_groups,
)
from prompt2gerber.kicad.anchor_check import check_constraints_preflight
from prompt2gerber.schemas import (
    ComponentDefinition,
    ComponentPin,
    ComponentSpec,
    DatasheetCitation,
    NetConnection,
    Netlist,
    NetSpec,
    PowerRail,
    ReferenceCircuit,
    ReferenceCircuitNet,
    ReferenceCircuitPart,
)


def _ldo_db_def(*, reviewed: bool = True) -> ComponentDefinition:
    return ComponentDefinition(
        mpn="TEST-LDO-3V3",
        manufacturer="Acme",
        role="ldo",
        package="SOT-223-3",
        footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2",
        datasheet_url="https://example.com/test-ldo.pdf",
        verification_tier="human_verified" if reviewed else "ai_extracted",
        pins=[
            ComponentPin(number="1", name="GND", type="power_in"),
            ComponentPin(number="2", name="VOUT", type="power_out"),
            ComponentPin(number="3", name="VIN", type="power_in"),
        ],
        reference_circuits=[
            ReferenceCircuit(
                id="typical_3v3",
                source=DatasheetCitation(page=7, figure="Figure 5: Typical Application"),
                parts=[
                    ReferenceCircuitPart(ref="CIN", kind="capacitor", value="10uF", required=True),
                    ReferenceCircuitPart(ref="COUT", kind="capacitor", value="22uF", required=True),
                ],
                nets=[
                    ReferenceCircuitNet(name="VIN", connections=["U1.3", "CIN.1"]),
                    ReferenceCircuitNet(name="VOUT", connections=["U1.2", "COUT.1"]),
                    ReferenceCircuitNet(name="GND", connections=["U1.1", "CIN.2", "COUT.2"]),
                ],
            )
        ],
    )


def test_netlist_compliance_against_validated_reference_circuits() -> None:
    """`validate_component_groups` checks required passives and mandatory pins against validated `reference_circuits`."""
    db = {"TEST-LDO-3V3": _ldo_db_def(reviewed=True)}

    # 1. Compliant netlist -> 0 reference_circuit warnings
    compliant = Netlist(
        project="GoodLdo",
        power_rails={
            "5V": PowerRail(type="dc", nominal_v=5.0),
            "3V3": PowerRail(type="dc", nominal_v=3.3),
        },
        components={
            "U1": ComponentSpec(symbol="Regulator_Linear:AMS1117-3.3", value="TEST-LDO-3V3", footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2", block="power", mpn="TEST-LDO-3V3", role="ldo"),
            "C1": ComponentSpec(symbol="Device:C", value="10uF", footprint="Capacitor_SMD:C_0603_1608Metric", block="power", role="decoupling"),
            "C2": ComponentSpec(symbol="Device:C", value="22uF", footprint="Capacitor_SMD:C_0805_2012Metric", block="power", role="decoupling"),
        },
        nets=[
            NetSpec(name="5V", connections=[NetConnection(ref="U1", pin="3"), NetConnection(ref="C1", pin="1")]),
            NetSpec(name="3V3", connections=[NetConnection(ref="U1", pin="2"), NetConnection(ref="C2", pin="1")]),
            NetSpec(name="GND", connections=[NetConnection(ref="U1", pin="1"), NetConnection(ref="C1", pin="2"), NetConnection(ref="C2", pin="2")]),
        ],
    )
    assert check_reference_circuit_compliance(compliant, db) == []

    # 2. Missing output capacitor COUT and unconnected GND pin 1 -> warnings emitted
    non_compliant = Netlist(
        project="BadLdo",
        power_rails={
            "5V": PowerRail(type="dc", nominal_v=5.0),
            "3V3": PowerRail(type="dc", nominal_v=3.3),
        },
        components={
            "U1": ComponentSpec(symbol="Regulator_Linear:AMS1117-3.3", value="TEST-LDO-3V3", footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2", block="power", mpn="TEST-LDO-3V3", role="ldo"),
            "C1": ComponentSpec(symbol="Device:C", value="10uF", footprint="Capacitor_SMD:C_0603_1608Metric", block="power", role="decoupling"),
        },
        nets=[
            NetSpec(name="5V", connections=[NetConnection(ref="U1", pin="3"), NetConnection(ref="C1", pin="1")]),
            NetSpec(name="3V3", connections=[NetConnection(ref="U1", pin="2")]),
            NetSpec(name="GND", connections=[NetConnection(ref="C1", pin="2")]),
        ],
    )
    report = validate_component_groups(non_compliant, component_db=db)
    rules = {w.rule for w in report.warnings}
    assert "reference_circuit_missing_part" in rules
    assert "reference_circuit_unconnected_pin" in rules

    # 3. Unreviewed DB component (`verification_tier='ai_extracted'`) is NOT enforced
    unrev_db = {"TEST-LDO-3V3": _ldo_db_def(reviewed=False)}
    assert check_reference_circuit_compliance(non_compliant, unrev_db) == []


def test_pcb_check_preflight_surfaces_reference_circuit_warnings(tmp_path: Path) -> None:
    """`check_constraints_preflight` (`pcb check`) includes validated `reference_circuits` compliance."""
    ws_comp_dir = tmp_path / "libs" / "components"
    ws_comp_dir.mkdir(parents=True)
    (ws_comp_dir / "test-ldo.json").write_text(
        json.dumps(_ldo_db_def(reviewed=True).model_dump(mode="json", exclude_none=True)),
        encoding="utf-8",
    )
    (tmp_path / "constraints.json").write_text(
        json.dumps({"project": "PcbCheckLdo", "board": {"width_mm": 50.0, "height_mm": 40.0, "layers": 2}}),
        encoding="utf-8",
    )
    netlist = Netlist(
        project="PcbCheckLdo",
        components={
            "U1": ComponentSpec(symbol="Regulator_Linear:AMS1117-3.3", value="TEST-LDO-3V3", footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2", block="power", mpn="TEST-LDO-3V3", role="ldo"),
        },
        nets=[
            NetSpec(name="5V", connections=[NetConnection(ref="U1", pin="3")]),
            NetSpec(name="3V3", connections=[NetConnection(ref="U1", pin="2")]),
            NetSpec(name="GND", connections=[NetConnection(ref="U1", pin="1")]),
        ],
    )
    issues = check_constraints_preflight(tmp_path, netlist)
    assert any(i.rule == "reference_circuit_missing_part" for i in issues)


def test_builtin_datasheet_eval_benchmark_metrics(tmp_path: Path) -> None:
    """12-component evaluation benchmark spans required families, scanned PDF, and multi-package part."""
    cases = build_builtin_eval_cases()
    assert 10 <= len(cases) <= 20
    categories = {c.category for c in cases}
    assert {"ldo", "buck", "mcu", "transceiver", "esd"} <= categories
    assert any(c.is_scanned for c in cases)
    assert any(c.is_multi_package for c in cases)

    empty_cache = tmp_path / "empty_ds_cache"
    empty_cache.mkdir()
    with patch("prompt2gerber.component_verify.get_cached_datasheets_dir", return_value=empty_cache):
        report = run_datasheet_eval(cases, work_dir=tmp_path)
    assert report.total_cases == len(cases)
    assert report.mean_pin_precision == 1.0
    assert report.mean_pin_recall == 1.0
    assert report.mean_value_accuracy == 1.0
    assert report.mean_connection_accuracy == 1.0
    assert report.scanned_detection_accuracy == 1.0
    assert report.all_ground_truth_valid is True
