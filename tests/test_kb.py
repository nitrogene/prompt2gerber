"""Tests for the curated PCB design knowledge base (`kb.py`, CLI, MCP, and rule_id links)."""

from __future__ import annotations

import json

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.engines.group_rules import validate_component_groups
from prompt2gerber.kb import (
    get_kb_rule,
    get_knowledge_dir,
    get_rule_thresholds,
    list_kb_rules,
    load_design_rules,
    search_kb,
)
from prompt2gerber.mcp_server import handle_mcp_request
from prompt2gerber.migration_audit import audit_workspace_migration
from prompt2gerber.schemas import Netlist


def test_kb_rules_and_sources_are_consistent() -> None:
    kb_dir = get_knowledge_dir()
    assert kb_dir is not None and kb_dir.is_dir()

    rules = load_design_rules()
    assert "rules-001" in rules
    assert "power-007" in rules
    assert "dfm-006" in rules

    for rule_id in rules:
        entry = get_kb_rule(rule_id)
        assert entry is not None
        assert entry["markdown"], f"{rule_id} missing markdown section in {entry['doc_path']}"
        assert entry["source_url"], f"{rule_id} missing entry in sources.md"


def test_kb_thresholds_and_search() -> None:
    thresholds = get_rule_thresholds("rules-003")
    assert thresholds["fine_pitch_max_mm"] == 0.50
    assert thresholds["default_track_width_warn_mm"] == 0.22

    hits = search_kb("TMDS")
    assert any(h["rule_id"] == "if-004" for h in hits)

    rules_only = list_kb_rules(topic="rules")
    assert len(rules_only) == 7
    assert all(r["topic"] == "rules" for r in rules_only)


def test_kb_cli_commands() -> None:
    runner = CliRunner()

    res_list = runner.invoke(app, ["kb", "list", "--topic", "power"])
    assert res_list.exit_code == 0
    assert "power-007" in res_list.stdout

    res_show = runner.invoke(app, ["kb", "show", "rules-003", "--json"])
    assert res_show.exit_code == 0
    payload = json.loads(res_show.stdout)
    assert payload["rule_id"] == "rules-003"
    assert payload["thresholds"]["fine_pitch_max_mm"] == 0.50

    res_search = runner.invoke(app, ["kb", "search", "stitching"])
    assert res_search.exit_code == 0
    assert "si-006" in res_search.stdout

    res_missing = runner.invoke(app, ["kb", "show", "nonexistent-999"])
    assert res_missing.exit_code == 1


def test_kb_mcp_tools() -> None:
    resp_search = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "kb_search", "arguments": {"query": "USB-C"}},
        }
    )
    assert resp_search is not None
    content_search = json.loads(resp_search["result"]["content"][0]["text"])
    assert any(r["rule_id"] == "if-001" for r in content_search["results"])

    resp_show = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "kb_show", "arguments": {"rule_id": "power-007"}},
        }
    )
    assert resp_show is not None
    content_show = json.loads(resp_show["result"]["content"][0]["text"])
    assert content_show["thresholds"]["default_phase_margin_deg"] == 65.0


def test_group_rules_and_migration_audit_emit_kb_rule_ids(tmp_path) -> None:
    netlist = Netlist.model_validate(
        {
            "project": "kb-test",
            "components": {
                "U1": {
                    "symbol": "MCU_ST_STM32:STM32F4",
                    "footprint": "Package_QFP:TQFP-144_20x20mm_P0.5mm",
                    "role": "mcu",
                    "block": "core",
                }
            },
            "power_rails": {"3V3": {"nominal_v": 3.3, "type": "buck"}},
            "nets": [
                {
                    "name": "3V3",
                    "connections": [{"ref": "U1", "pin": "1"}],
                }
            ],
        }
    )
    report = validate_component_groups(netlist, component_db={})
    rules_by_code = {w.rule: w.rule_id for w in report.warnings}
    assert rules_by_code["missing_decoupling"] == "power-001"
    assert rules_by_code["missing_test_point"] == "dfm-006"

    (tmp_path / "netlist.json").write_text(
        json.dumps(netlist.model_dump(mode="json")),
        encoding="utf-8",
    )
    (tmp_path / "constraints.json").write_text(
        json.dumps(
            {
                "board": {"width_mm": 50.0, "height_mm": 50.0, "layers": 4},
                "net_classes": {
                    "default": {"track_width_mm": 0.25, "clearance_mm": 0.20},
                },
            }
        ),
        encoding="utf-8",
    )
    audit_items = audit_workspace_migration(tmp_path)
    audit_by_code = {item.code: item.rule_id for item in audit_items}
    assert audit_by_code["fine_pitch_rule_too_wide"] == "rules-003"
    assert audit_by_code["missing_test_points"] == "dfm-006"
