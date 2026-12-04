"""Integration tests for unified `build` / `generate` orchestration and build reports."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.engines.group_rules import GroupValidationReport
from prompt2gerber.engines.placer import PlacementResult
from prompt2gerber.kicad.pcb_adapter import DrcReport
from prompt2gerber.kicad.sch_compiler import ErcReport
from prompt2gerber.orchestrator import run_full_build, run_generate
from prompt2gerber.pipeline1 import Pipeline1Result
from prompt2gerber.pipeline2 import Pipeline2Result
from prompt2gerber.scaffolder import scaffold_project

runner = CliRunner()


def _fake_p1(ws: Path) -> Pipeline1Result:
    return Pipeline1Result(
        workspace=ws,
        net_file=ws / f"{ws.name}.net",
        sch_file=ws / f"{ws.name}.kicad_sch",
        group_report=GroupValidationReport(ok=True, errors=[], warnings=[]),
        erc=ErcReport(ok=True, errors_count=0, warnings_count=0),
    )


def _fake_p2(ws: Path) -> Pipeline2Result:
    return Pipeline2Result(
        workspace=ws,
        pcb_file=ws / f"{ws.name}.kicad_pcb",
        dsn_file=ws / "routing" / f"{ws.name}.dsn",
        ses_file=ws / "routing" / f"{ws.name}.ses",
        placement=PlacementResult(placements={}, hpwl_mm=2.5, overlaps=0, out_of_bounds=0),
        routing_metrics={"success": True, "summary": "100% routed with 0 violations"},
        ses_metrology=None,
        stitching_vias_added=8,
        drc=DrcReport(
            ok=True,
            violations_count=0,
            unconnected_count=0,
            raw_report_path=ws / "fab" / "reports" / "drc.json",
        ),
        gerber_files=[ws / "fab" / "gerbers" / f"{ws.name}-F_Cu.gbr"],
        drill_files=[ws / "fab" / "gerbers" / f"{ws.name}.drl"],
        svg_preview=ws / "fab" / "reports" / "board_preview.svg",
    )


def test_run_full_build_and_reports(tmp_path: Path) -> None:
    """`run_full_build` runs Pipeline 1 + Pipeline 2 and writes JSON/Markdown build reports."""
    ws, agent_file = scaffold_project(tmp_path / "FullDemo", agent="antigravity")
    agent_text = agent_file.read_text(encoding="utf-8")
    assert "prompt2gerber sch build" in agent_text
    assert "prompt2gerber pcb build" in agent_text
    assert "prompt2gerber build" in agent_text

    with (
        patch("prompt2gerber.orchestrator.run_pipeline1", return_value=_fake_p1(ws)),
        patch("prompt2gerber.orchestrator.run_pipeline2", return_value=_fake_p2(ws)),
    ):
        res = run_full_build(ws)

    assert res.report_json.is_file()
    assert res.report_md.is_file()
    report_data = json.loads(res.report_json.read_text(encoding="utf-8"))
    assert report_data["erc"]["ok"] is True
    assert report_data["drc"]["ok"] is True
    assert report_data["stitching_vias_added"] == 8
    assert len(report_data["bom"]) == 2
    assert "# Build Report: FullDemo" in res.report_md.read_text(encoding="utf-8")
    assert res.bringup_md is not None and res.bringup_md.is_file()
    bringup_text = res.bringup_md.read_text(encoding="utf-8")
    assert "# Hardware Bring-Up Checklist: FullDemo" in bringup_text
    assert "`VCC_3V3`" in bringup_text
    assert "3.13 V – 3.46 V" in bringup_text


def test_run_generate_multilayer_mcu_flow(tmp_path: Path) -> None:
    """`run_generate` scaffolds a workspace, synthesizes a 4-layer MCU netlist, and builds."""
    ws = tmp_path / "McuBoard"
    mcu_payload = {
        "project": "McuBoard",
        "version": "0.1.0",
        "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "ldo"}},
        "functional_blocks": {
            "mcu": {"title": "MCU", "description": "ESP32-S3 + decoupling", "components": ["U1", "C1"]}
        },
        "components": {
            "U1": {
                "symbol": "RF_Module:ESP32-S3-WROOM-1",
                "footprint": "RF_Module:ESP32-S3-WROOM-1",
                "mpn": "ESP32-S3-WROOM-1-N16R2",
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
            {"name": "VCC_3V3", "connections": [{"ref": "U1", "pin": "2"}, {"ref": "C1", "pin": "1"}]},
            {"name": "GND", "connections": [{"ref": "U1", "pin": "1"}, {"ref": "C1", "pin": "2"}]},
        ],
        "board_hints": {"width_mm": 55.0, "height_mm": 40.0, "layers": 4},
    }

    with (
        patch(
            "prompt2gerber.llm.repair.compile_netlist_to_schematic",
            return_value=(ws / "McuBoard.net", ws / "McuBoard.kicad_sch", ErcReport(True, 0, 0)),
        ),
        patch("prompt2gerber.orchestrator.run_pipeline2", return_value=_fake_p2(ws)),
    ):
        res = run_generate(
            prompt="4-layer ESP32-S3 board",
            workspace_dir=ws,
            agent="claude",
            llm_client=lambda _s, _u: mcu_payload,
        )

    assert (ws / "CLAUDE.md").is_file()
    assert res.repair is not None and res.repair.success is True
    constraints = json.loads((ws / "constraints.json").read_text(encoding="utf-8"))
    assert constraints["board"]["layers"] == 4
    assert res.report_md.is_file()


def test_cli_build_and_generate(tmp_path: Path) -> None:
    """`prompt2gerber build` and `prompt2gerber generate` print unified summaries."""
    ws, _ = scaffold_project(tmp_path / "CliFull", agent="antigravity")
    with (
        patch("prompt2gerber.orchestrator.run_pipeline1", return_value=_fake_p1(ws)),
        patch("prompt2gerber.orchestrator.run_pipeline2", return_value=_fake_p2(ws)),
    ):
        res_build = runner.invoke(app, ["build", str(ws)])
    assert res_build.exit_code == 0
    assert "ERC       : PASS" in res_build.stdout
    assert "DRC       : PASS" in res_build.stdout

    history_file = ws / "fab" / "reports" / "build_history.jsonl"
    assert history_file.is_file()
    entries = [json.loads(line) for line in history_file.read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 1
    assert entries[0]["command"] == "build"
    assert entries[0]["status"] == "ok"
    assert entries[0]["details"]["drc_ok"] is True

    with patch("prompt2gerber.cli.run_pipeline2", side_effect=RuntimeError("boom")):
        res_err = runner.invoke(app, ["pcb", "build", str(ws)])
    assert res_err.exit_code == 1
    entries = [json.loads(line) for line in history_file.read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 2
    assert entries[1]["command"] == "pcb build"
    assert entries[1]["status"] == "error"
    assert "boom" in entries[1]["error"]
