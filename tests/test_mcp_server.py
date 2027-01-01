"""Unit tests for the local MCP JSON-RPC 2.0 stdio server (`prompt2gerber mcp`)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.engines.group_rules import GroupValidationReport
from prompt2gerber.engines.placer import PlacementResult
from prompt2gerber.kicad.indexer import SymbolPin
from prompt2gerber.kicad.pcb_adapter import DrcReport
from prompt2gerber.kicad.sch_compiler import ErcReport
from prompt2gerber.mcp_server import handle_mcp_request, serve_mcp_stdio
from prompt2gerber.orchestrator import FullBuildResult
from prompt2gerber.pipeline1 import Pipeline1Result
from prompt2gerber.pipeline2 import Pipeline2Result


def test_mcp_initialize_list_and_stdio_loop() -> None:
    """`serve_mcp_stdio` handles initialize, notifications, tools/list, ping, and parse errors."""
    stdin = io.StringIO(
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}),
                "not-json",
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    serve_mcp_stdio(stdin=stdin, stdout=stdout)

    responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert len(responses) == 4
    assert responses[0]["id"] == 1
    assert responses[0]["result"]["serverInfo"]["name"] == "prompt2gerber"
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert tool_names == {
        "search",
        "component_lookup",
        "component_fetch_datasheet",
        "component_verify",
        "datasheet_extract",
        "datasheet_render_page",
        "component_review",
        "pins",
        "sch_build",
        "pcb_build",
        "build",
        "kb_search",
        "kb_show",
        "blocks_search",
        "blocks_show",
        "pcb_check",
        "pcb_inspect",
    }
    assert responses[2]["result"] == {}
    assert responses[3]["error"]["code"] == -32700


def test_mcp_tool_calls_search_pins_sch_pcb_build(tmp_path: Path) -> None:
    """All 5 MCP tools execute and return structured JSON payloads."""
    with patch("prompt2gerber.mcp_server.get_symbol_pins", return_value=[SymbolPin("1", "GND", "power_in")]):
        res_pins = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "pins", "arguments": {"symbol": "Device:R"}},
            }
        )
    assert res_pins is not None and res_pins["result"]["isError"] is False
    pins_payload = json.loads(res_pins["result"]["content"][0]["text"])
    assert pins_payload == {"symbol": "Device:R", "pins": [{"number": "1", "name": "GND", "type": "power_in"}]}

    res_search = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "search", "arguments": {"query": "tps54331", "kind": "db"}},
        }
    )
    assert res_search is not None and res_search["result"]["isError"] is False
    search_payload = json.loads(res_search["result"]["content"][0]["text"])
    assert any(item["mpn"] == "TPS54331DR" for item in search_payload["db"])

    p1 = Pipeline1Result(
        workspace=tmp_path,
        net_file=tmp_path / "Demo.net",
        sch_file=tmp_path / "Demo.kicad_sch",
        group_report=GroupValidationReport(ok=True, errors=[], warnings=[]),
        erc=ErcReport(ok=True, errors_count=0, warnings_count=0),
    )
    p2 = Pipeline2Result(
        workspace=tmp_path,
        pcb_file=tmp_path / "Demo.kicad_pcb",
        dsn_file=tmp_path / "routing" / "Demo.dsn",
        ses_file=tmp_path / "routing" / "Demo.ses",
        placement=PlacementResult(placements={}, hpwl_mm=1.0, overlaps=0, out_of_bounds=0),
        routing_metrics={"success": True},
        ses_metrology=None,
        stitching_vias_added=2,
        drc=DrcReport(ok=True, violations_count=0, unconnected_count=0, raw_report_path=tmp_path / "drc.json"),
        gerber_files=[],
        drill_files=[],
        svg_preview=None,
    )
    full = FullBuildResult(
        workspace=tmp_path,
        pipeline1=p1,
        pipeline2=p2,
        report_json=tmp_path / "build_report.json",
        report_md=tmp_path / "build_report.md",
        bringup_md=tmp_path / "bringup.md",
    )

    with (
        patch("prompt2gerber.mcp_server.run_pipeline1", return_value=p1),
        patch("prompt2gerber.mcp_server.run_pipeline2", return_value=p2),
        patch("prompt2gerber.mcp_server.run_full_build", return_value=full),
    ):
        res_sch = handle_mcp_request(
            {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "sch_build", "arguments": {"workspace": str(tmp_path)}}}
        )
        res_pcb = handle_mcp_request(
            {"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "pcb_build", "arguments": {"workspace": str(tmp_path), "fast": True}}}
        )
        res_build = handle_mcp_request(
            {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "build", "arguments": {"workspace": str(tmp_path), "fab": "jlcpcb"}}}
        )

    assert json.loads(res_sch["result"]["content"][0]["text"])["ok"] is True  # type: ignore[index]
    assert json.loads(res_pcb["result"]["content"][0]["text"])["ok"] is True  # type: ignore[index]
    build_payload = json.loads(res_build["result"]["content"][0]["text"])  # type: ignore[index]
    assert build_payload["ok"] is True
    assert build_payload["bringup_md"].endswith("bringup.md")


def test_cli_mcp_invokes_server() -> None:
    """`prompt2gerber mcp` launches `serve_mcp_stdio`."""
    runner = CliRunner()
    with patch("prompt2gerber.mcp_server.serve_mcp_stdio") as mock_serve:
        res = runner.invoke(app, ["mcp"])
    assert res.exit_code == 0
    mock_serve.assert_called_once_with()


def test_mcp_install_merges_existing_global_config(tmp_path: Path) -> None:
    """`prompt2gerber mcp install` merges into existing global MCP configs without clobbering."""
    from prompt2gerber.scaffolder import install_global_mcp_config

    agy_cfg = tmp_path / ".gemini" / "antigravity" / "mcp_config.json"
    agy_cfg.parent.mkdir(parents=True)
    agy_cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "foo"}}}), encoding="utf-8")

    written = install_global_mcp_config(agent="antigravity", home_dir=tmp_path)
    assert agy_cfg.resolve() in written
    data = json.loads(agy_cfg.read_text(encoding="utf-8"))
    assert "other" in data["mcpServers"]
    assert data["mcpServers"]["prompt2gerber"]["args"] == ["mcp"]
