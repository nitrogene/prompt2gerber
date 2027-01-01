"""Unit tests for the agnostic LLM client and automated ERC repair loop."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.kicad.sch_compiler import ErcReport
from prompt2gerber.llm import RepairResult, generate_and_repair_netlist
from prompt2gerber.scaffolder import scaffold_project

runner = CliRunner()


def _valid_netlist(project: str = "Demo") -> dict:
    return {
        "project": project,
        "version": "0.1.0",
        "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "input"}},
        "functional_blocks": {
            "led": {"title": "LED", "description": "Status LED", "components": ["R1", "D1"]}
        },
        "components": {
            "R1": {
                "symbol": "Device:R",
                "footprint": "Resistor_SMD:R_0603_1608Metric",
                "value": "1k",
                "block": "led",
                "role": "resistor",
            },
            "D1": {
                "symbol": "Device:LED",
                "footprint": "LED_SMD:LED_0603_1608Metric",
                "value": "GREEN",
                "block": "led",
                "role": "led",
            },
        },
        "nets": [
            {"name": "VCC_3V3", "connections": [{"ref": "R1", "pin": "1"}]},
            {"name": "SIG", "connections": [{"ref": "R1", "pin": "2"}, {"ref": "D1", "pin": "2"}]},
            {"name": "GND", "connections": [{"ref": "D1", "pin": "1"}]},
        ],
        "board_hints": {"width_mm": 65.0, "height_mm": 45.0, "layers": 4},
    }


def test_repair_loop_converges_after_schema_and_erc_failures(tmp_path: Path) -> None:
    """Repair loop feeds schema and ERC errors back to the LLM and converges on attempt 3."""
    ws, _ = scaffold_project(tmp_path / "RepairBoard", agent="antigravity")

    bad_schema_payload = {"project": "RepairBoard"}  # missing components & nets
    valid_payload = _valid_netlist("RepairBoard")

    calls: list[str] = []

    def fake_llm(system_prompt: str, user_prompt: str) -> dict:
        calls.append(user_prompt)
        if len(calls) == 1:
            return bad_schema_payload
        return valid_payload

    erc_fail = ErcReport(
        ok=False,
        errors_count=1,
        warnings_count=0,
        violations=[{"severity": "error", "type": "power_pin_not_driven", "description": "No PWR"}],
    )
    erc_ok = ErcReport(ok=True, errors_count=0, warnings_count=0)

    with patch(
        "prompt2gerber.llm.repair.compile_netlist_to_schematic",
        side_effect=[
            (ws / "RepairBoard.net", ws / "RepairBoard.kicad_sch", erc_fail),
            (ws / "RepairBoard.net", ws / "RepairBoard.kicad_sch", erc_ok),
        ],
    ):
        res = generate_and_repair_netlist(
            prompt="Make a 3.3V LED board",
            workspace_dir=ws,
            max_retries=3,
            llm_client=fake_llm,
        )

    assert res.success is True
    assert res.iterations == 3
    assert len(res.errors_history) == 2
    assert "schema validation failed" in calls[1]
    assert "power_pin_not_driven" in calls[2]

    constraints = json.loads((ws / "constraints.json").read_text(encoding="utf-8"))
    assert constraints["board"]["width_mm"] == 65.0
    assert constraints["board"]["height_mm"] == 45.0
    assert constraints["board"]["layers"] == 4


def test_repair_loop_exhausts_retries(tmp_path: Path) -> None:
    """`generate_and_repair_netlist` returns `success=False` after `max_retries`."""
    ws, _ = scaffold_project(tmp_path / "FailBoard", agent="antigravity")

    res = generate_and_repair_netlist(
        prompt="Impossible",
        workspace_dir=ws,
        max_retries=2,
        llm_client=lambda _s, _u: {"bad": "json"},
    )
    assert res.success is False
    assert res.iterations == 2
    assert len(res.errors_history) == 2


def test_cli_sch_generate(tmp_path: Path) -> None:
    """`prompt2gerber sch generate` reports convergence via CLI."""
    fake_res = RepairResult(
        success=True,
        iterations=1,
        netlist=None,
        erc=ErcReport(ok=True, errors_count=0, warnings_count=1),
    )
    with patch("prompt2gerber.cli.generate_and_repair_netlist", return_value=fake_res):
        result = runner.invoke(app, ["sch", "generate", "LED blinker", "-w", str(tmp_path)])
    assert result.exit_code == 0
    assert "Converged in 1 iteration(s)" in result.stdout


def test_repair_loop_catches_network_oserror(tmp_path: Path) -> None:
    """`generate_and_repair_netlist` catches OSError/TimeoutError from custom LLM clients."""
    ws, _ = scaffold_project(tmp_path / "TimeoutBoard", agent="antigravity")

    def _failing_client(_sys: str, _usr: str) -> dict:
        raise TimeoutError("simulated API timeout")

    res = generate_and_repair_netlist(
        prompt="LED blinker",
        workspace_dir=ws,
        max_retries=2,
        llm_client=_failing_client,
    )
    assert res.success is False
    assert res.iterations == 2
    assert len(res.errors_history) == 2
    assert all("LLM request failed" in msg for msg in res.errors_history)
    assert "simulated API timeout" in res.failure_summary


def test_repair_loop_injects_pinouts_and_validates_db_pins(tmp_path: Path) -> None:
    """`generate_and_repair_netlist` injects pinouts for mentioned MPNs and catches invalid DB pins pre-ERC."""
    ws, _ = scaffold_project(tmp_path / "BuckBoard", agent="antigravity")
    captured_sys_prompts: list[str] = []
    captured_user_prompts: list[str] = []

    def _client(sys_prompt: str, user_prompt: str) -> dict:
        captured_sys_prompts.append(sys_prompt)
        captured_user_prompts.append(user_prompt)
        bad_pin = "99" if len(captured_sys_prompts) == 1 else "2"
        return {
            "project": "BuckBoard",
            "components": {
                "U1": {
                    "mpn": "TPS54331DR",
                    "symbol": "Regulator_Switching:TPS54331",
                    "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                    "role": "buck",
                    "block": "power",
                },
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "role": "resistor",
                    "block": "power",
                },
            },
            "nets": [
                {
                    "name": "VIN",
                    "connections": [{"ref": "U1", "pin": bad_pin}, {"ref": "R1", "pin": "1"}],
                },
                {
                    "name": "GND",
                    "connections": [{"ref": "U1", "pin": "7"}, {"ref": "R1", "pin": "2"}],
                },
            ],
        }

    ok_erc = ErcReport(ok=True, errors_count=0, warnings_count=0)
    with patch(
        "prompt2gerber.llm.repair.compile_netlist_to_schematic",
        return_value=(ws / "BuckBoard.kicad_sch", ws / "netlist.json", ok_erc),
    ) as mock_compile:
        res = generate_and_repair_netlist(
            prompt="Design a 12V to 5V buck converter using TPS54331",
            workspace_dir=ws,
            max_retries=3,
            llm_client=_client,
        )

    assert res.success is True
    assert res.iterations == 2
    assert mock_compile.call_count == 1
    assert "Selected Component Pinouts (data/components):" in captured_sys_prompts[0]
    assert "TPS54331DR:" in captured_sys_prompts[0]
    assert "U1.99 is not a valid pin on TPS54331DR" in captured_user_prompts[1]


