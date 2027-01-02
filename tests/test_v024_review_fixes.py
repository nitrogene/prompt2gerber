"""Regression tests for v0.2.4 technical review fixes."""

from __future__ import annotations

import io
import json
import math
import re
import urllib.error
from pathlib import Path
from typing import Self

import pytest

from prompt2gerber.bringup import _probe_info, build_bringup_plan
from prompt2gerber.bringup_ui import (
    _parse_pcb_geometry,
    _split_top_level_footprints,
    render_bringup_html,
)
from prompt2gerber.enclosure_ui import render_enclosure_ui_html
from prompt2gerber.engines.routing import fastroute_manager
from prompt2gerber.kicad.anchor_check import (
    _parse_kicad_mod_pads,
    _transform_pad,
    check_constraints_preflight,
)
from prompt2gerber.kicad.sch_layout import write_hierarchical_schematic
from prompt2gerber.pcb_ui import render_macro_ui_html
from prompt2gerber.schemas import Netlist
from prompt2gerber.schemas.component_db import get_builtin_symbols_dir


def test_deterministic_schematic_uuids(tmp_path: Path) -> None:
    """Two runs of `write_hierarchical_schematic` produce byte-for-byte identical output."""
    sym_dir = tmp_path / "symbols"
    sym_dir.mkdir()
    (sym_dir / "Device.kicad_sym").write_text(
        """(kicad_symbol_lib (version 20241209)
  (symbol "R"
    (symbol "R_1_1"
      (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))
      (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2"))
    )
  )
)
""",
        encoding="utf-8",
    )
    netlist = Netlist.model_validate(
        {
            "project": "DetUuid",
            "functional_blocks": {"blk1": {"title": "Block 1", "description": "Test"}},
            "power_rails": {"3V3": {"nominal_v": 3.3, "type": "regulated"}},
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "role": "resistor",
                    "block": "blk1",
                }
            },
            "nets": [
                {"name": "3V3", "connections": [{"ref": "R1", "pin": "1"}]},
                {"name": "GND", "connections": [{"ref": "R1", "pin": "2"}]},
            ],
        }
    )

    run1_dir = tmp_path / "run1"
    run2_dir = tmp_path / "run2"
    files1 = write_hierarchical_schematic(netlist, run1_dir / "DetUuid.kicad_sch", sym_dir)
    files2 = write_hierarchical_schematic(netlist, run2_dir / "DetUuid.kicad_sch", sym_dir)
    assert [f.name for f in files1] == [f.name for f in files2]

    for f1, f2 in zip(files1, files2, strict=True):
        text1 = f1.read_text(encoding="utf-8")
        text2 = f2.read_text(encoding="utf-8")
        assert text1 == text2
        uuids = re.findall(r'\(uuid "([^"]+)"\)', text1)
        assert uuids, f"Expected UUIDs in {f1.name}"
        assert len(uuids) == len(set(uuids)), f"Duplicate UUID in {f1.name}"


def test_builtin_symbols_dir_exposes_custom_libs() -> None:
    sym_dir = get_builtin_symbols_dir()
    assert sym_dir is not None
    assert (sym_dir / "Custom_MixedSignal.kicad_sym").is_file()
    assert (sym_dir / "FPGA_Lattice.kicad_sym").is_file()


def test_bringup_html_escapes_title_and_avoids_inline_handlers() -> None:
    state = {
        "project": "<script>alert(1)</script>",
        "board": {"width_mm": 50.0, "height_mm": 40.0, "outline_polygon_mm": None, "mounting_holes": []},
        "components": [],
        "steps": [
            {
                "id": "res-x');alert(1);//",
                "phase": "diff_pair",
                "power_off": True,
                "title": "Check <img src=x onerror=alert(1)>",
                "expected": "OK",
                "unit": "Ω",
                "probe_pos": None,
                "probe_neg": None,
            }
        ],
        "results": {},
    }
    doc = render_bringup_html(state, session_token="tok123")
    assert "<script>alert(1)</script>" not in doc
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in doc
    assert 'onclick="setStatus(' not in doc
    assert 'onchange="STATE.results' not in doc
    assert "['continuity', 'isolation', 'diff_pair'].includes(s.phase)" in doc


def test_enclosure_and_pcb_html_escape_untrusted_strings() -> None:
    enc_html = render_enclosure_ui_html(
        {
            "project": "<img src=x onerror=alert(1)>",
            "board_width_mm": 50.0,
            "board_height_mm": 40.0,
            "inner_height_mm": 12.0,
            "cutouts": [{"ref": "</script><script>alert(1)</script>"}],
            "has_glb": False,
        },
        session_token="tok",
    )
    assert "<img src=x onerror=alert(1)>" not in enc_html
    assert "</script><script>alert(1)</script>" not in enc_html
    assert "&lt;img src=x onerror=alert(1)&gt;" in enc_html

    pcb_html = render_macro_ui_html(
        {
            "project": "SafeProj",
            "board": {"width_mm": 50.0, "height_mm": 40.0, "mounting_holes": []},
            "anchors": {},
            "available_components": [],
        },
        session_token="tok",
    )
    assert "esc(a.ref)" in pcb_html
    assert "esc(a.label)" in pcb_html
    assert "X-P2G-Token" in pcb_html


def test_bringup_pcb_parser_handles_spaces_long_pads_and_rotation(tmp_path: Path) -> None:
    padding = " " * 350
    pcb_text = (
        '(kicad_pcb (version 20240108)\n'
        '  (footprint "Custom:LongPad"\n'
        '    (layer "F.Cu")\n'
        '    (at 10.0 20.0 0)\n'
        '    (property "Reference" "U1")\n'
        f'    (pad "1" smd rect (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25){padding}'
        ' (at 0 0 45) (size 4.0 2.0))\n'
        '  )\n'
        ')\n'
    )
    assert len(_split_top_level_footprints(pcb_text)) == 1
    pcb_path = tmp_path / "board.kicad_pcb"
    pcb_path.write_text(pcb_text, encoding="utf-8")
    comps, pad_lookup = _parse_pcb_geometry(pcb_path)
    assert len(comps) == 1
    assert "U1.1" in pad_lookup
    expected_span = round((4.0 + 2.0) * math.cos(math.radians(45)), 3)
    assert pad_lookup["U1.1"]["w"] == pytest.approx(expected_span, abs=0.01)
    assert pad_lookup["U1.1"]["h"] == pytest.approx(expected_span, abs=0.01)


def test_anchor_check_invalid_constraints_and_long_rotated_pad(tmp_path: Path) -> None:
    (tmp_path / "constraints.json").write_text("{not valid json", encoding="utf-8")
    netlist = Netlist.model_validate(
        {
            "project": "BadConstraints",
            "functional_blocks": {"blk1": {"title": "Main", "description": "Main"}},
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "role": "resistor",
                    "block": "blk1",
                }
            },
            "nets": [{"name": "GND", "connections": [{"ref": "R1", "pin": "1"}]}],
        }
    )
    issues = check_constraints_preflight(tmp_path, netlist)
    assert len(issues) == 1
    assert issues[0].severity == "error"
    assert issues[0].rule == "rules-001"

    padding = " " * 350
    mod_path = tmp_path / "LongRot.kicad_mod"
    mod_path.write_text(
        f'(footprint "LongRot"\n'
        f'  (pad "1" smd rect (layers "F.Cu"){padding} (at 1.0 0.0 90) (size 4.0 2.0))\n'
        f')\n',
        encoding="utf-8",
    )
    pads = _parse_kicad_mod_pads(mod_path)
    assert len(pads) == 1
    assert pads[0][6] == 90.0
    _, _, pw, ph = _transform_pad(1.0, 0.0, 4.0, 2.0, 10.0, 10.0, 0.0, pad_rot_deg=90.0)
    assert pw == pytest.approx(2.0, abs=1e-6)
    assert ph == pytest.approx(4.0, abs=1e-6)

    _, _, pw45, ph45 = _transform_pad(0.0, 0.0, 4.0, 2.0, 10.0, 10.0, 45.0, pad_rot_deg=0.0)
    expected45 = (4.0 + 2.0) * math.sqrt(2) / 2
    assert pw45 == pytest.approx(expected45, abs=1e-6)
    assert ph45 == pytest.approx(expected45, abs=1e-6)


def test_bringup_plan_unique_sanitized_ids_and_non_passive_probe() -> None:
    netlist = Netlist.model_validate(
        {
            "project": "BringupIds",
            "functional_blocks": {"blk1": {"title": "Main", "description": "Main"}},
            "power_rails": {"+3V3/A": {"nominal_v": 3.3, "type": "regulated"}},
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "role": "resistor",
                    "block": "blk1",
                },
                "U1": {
                    "symbol": "MCU:STM32",
                    "footprint": "Package_QFP:LQFP-48",
                    "value": "STM32",
                    "role": "mcu",
                    "block": "blk1",
                },
                "SW1": {
                    "symbol": "Switch:SW_Push_LED",
                    "footprint": "Button_Switch_SMD:SW_SPST",
                    "value": "LED_BTN",
                    "role": "led button",
                    "block": "blk1",
                },
            },
            "nets": [
                {
                    "name": "+3V3/A",
                    "connections": [
                        {"ref": "R1", "pin": "1"},
                        {"ref": "U1", "pin": "1"},
                    ],
                },
                {"name": "GND", "connections": [{"ref": "R1", "pin": "2"}, {"ref": "U1", "pin": "2"}]},
            ],
        }
    )
    probe = _probe_info("+3V3/A", netlist)
    assert probe["ref"] == "U1"

    plan = build_bringup_plan(netlist)
    ids = [s["id"] for s in plan["steps"]]
    assert len(ids) == len(set(ids)), f"Duplicate step IDs: {ids}"
    assert "fn-led-SW1" in ids
    assert "fn-btn-SW1" in ids
    assert "res-3V3_A" in ids
    assert all(re.fullmatch(r"[A-Za-z0-9_-]+", sid) for sid in ids)


def test_fastroute_download_retries_and_streams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}
    payload = b"fastroute-archive-bytes" * 100

    class _FakeResp(io.BytesIO):
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    def _fake_urlopen(url: str, timeout: int = 60) -> _FakeResp:
        attempts["n"] += 1
        if attempts["n"] < 2:
            raise urllib.error.URLError("transient network blip")
        return _FakeResp(payload)

    monkeypatch.setattr(fastroute_manager.urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr(fastroute_manager.time, "sleep", lambda _s: None)

    dest = tmp_path / "archive.tar.gz"
    fastroute_manager._download_file_with_retries("https://example.invalid/a.tar.gz", dest)
    assert attempts["n"] == 2
    assert dest.read_bytes() == payload


def test_mcp_workspace_root_confinement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from prompt2gerber.mcp_server import (
        MCP_ROOT_ENV_VAR,
        _resolve_mcp_workspace,
        handle_mcp_request,
    )

    allowed_a = tmp_path / "allowed_a"
    allowed_b = tmp_path / "allowed_b"
    outside = tmp_path / "outside"
    for d in (allowed_a, allowed_b, outside):
        d.mkdir()
    child = allowed_a / "proj1"
    child.mkdir()

    monkeypatch.setenv(MCP_ROOT_ENV_VAR, f"{allowed_a}{os.pathsep}{allowed_b}")
    assert _resolve_mcp_workspace(child) == child.resolve()
    assert _resolve_mcp_workspace(allowed_b) == allowed_b.resolve()

    with pytest.raises(PermissionError, match=MCP_ROOT_ENV_VAR):
        _resolve_mcp_workspace(outside)

    # Path traversal out of allowed root must be rejected via MCP JSON-RPC without side effects
    resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 42,
            "method": "tools/call",
            "params": {"name": "pcb_check", "arguments": {"workspace": str(allowed_a / ".." / "outside")}},
        }
    )
    assert resp is not None
    assert resp["result"]["isError"] is True
    assert MCP_ROOT_ENV_VAR in resp["result"]["content"][0]["text"]
    assert not (outside / "build_history.jsonl").exists()


def test_mcp_startup_notice_and_local_config_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`serve_mcp_stdio` warns on stderr when `PROMPT2GERBER_MCP_ROOT` is unset; `--init` pins it."""
    from prompt2gerber.mcp_server import MCP_ROOT_ENV_VAR, serve_mcp_stdio
    from prompt2gerber.scaffolder import scaffold_project

    monkeypatch.delenv(MCP_ROOT_ENV_VAR, raising=False)
    err_buf = io.StringIO()
    out_buf = io.StringIO()
    serve_mcp_stdio(stdin=io.StringIO(""), stdout=out_buf, stderr=err_buf)
    assert MCP_ROOT_ENV_VAR in err_buf.getvalue()
    assert out_buf.getvalue() == ""

    ws, _ = scaffold_project(tmp_path / "ClaudeBoard", agent="claude")
    mcp_cfg = json.loads((ws / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp_cfg["mcpServers"]["prompt2gerber"]["env"][MCP_ROOT_ENV_VAR] == str(ws.resolve())


def test_strict_reviewed_and_build_report_unreviewed_listing(tmp_path: Path) -> None:
    """`--strict-reviewed` blocks unreviewed components and `write_build_reports` lists them."""
    from prompt2gerber.engines.placer import PlacementResult
    from prompt2gerber.kicad.pcb_adapter import DrcReport
    from prompt2gerber.orchestrator import write_build_reports
    from prompt2gerber.pipeline1 import collect_unreviewed_items, run_pipeline1
    from prompt2gerber.scaffolder import scaffold_project
    from prompt2gerber.schemas import Netlist

    ws, _ = scaffold_project(tmp_path / "UnrevBoard", agent="antigravity")
    local_comp_dir = ws / "libs" / "components"
    local_comp_dir.mkdir(parents=True, exist_ok=True)
    (local_comp_dir / "draft_ic.json").write_text(
        json.dumps(
            {
                "mpn": "DRAFT-IC-99",
                "manufacturer": "Acme",
                "family": "power",
                "role": "regulator",
                "package": "SOIC-8",
                "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                "symbol": "Custom:DRAFT99",
                "datasheet_url": "https://example.com/draft99.pdf",
                "verification_tier": "ai_extracted",
            }
        ),
        encoding="utf-8",
    )
    netlist_dict = {
        "project": "UnrevBoard",
        "components": {
            "U1": {
                "mpn": "DRAFT-IC-99",
                "symbol": "Custom:DRAFT99",
                "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                "role": "regulator",
                "block": "power",
            }
        },
        "nets": [{"name": "GND", "connections": [{"ref": "U1", "pin": "1"}]}],
    }
    (ws / "netlist.json").write_text(json.dumps(netlist_dict), encoding="utf-8")
    netlist = Netlist.model_validate(netlist_dict)

    unrev_comps, unrev_blocks = collect_unreviewed_items(netlist, workspace_dir=ws)
    assert unrev_comps == ["U1 (DRAFT-IC-99)"]
    assert unrev_blocks == []

    with pytest.raises(ValueError, match="Strict review policy"):
        run_pipeline1(ws, strict_reviewed=True)

    # build_report.md and build_report.json both surface the unreviewed component
    from prompt2gerber.pipeline2 import Pipeline2Result

    fake_p2 = Pipeline2Result(
        workspace=ws,
        pcb_file=ws / "UnrevBoard.kicad_pcb",
        dsn_file=ws / "routing" / "UnrevBoard.dsn",
        ses_file=ws / "routing" / "UnrevBoard.ses",
        placement=PlacementResult(
            placements={}, hpwl_mm=10.0, overlaps=0, out_of_bounds=0
        ),
        routing_metrics={"summary": "100% routed"},
        ses_metrology=None,
        stitching_vias_added=0,
        drc=DrcReport(
            ok=True, violations_count=0, unconnected_count=0, raw_report_path=ws / "fab/reports/drc.json"
        ),
        gerber_files=[],
        drill_files=[],
        svg_preview=None,
    )
    report_json, report_md = write_build_reports(ws, netlist, None, fake_p2)
    rep_data = json.loads(report_json.read_text(encoding="utf-8"))
    assert rep_data["unreviewed_components"] == ["U1 (DRAFT-IC-99)"]
    md_text = report_md.read_text(encoding="utf-8")
    assert "## Verification Status (Unreviewed Assets)" in md_text
    assert "`U1 (DRAFT-IC-99)`" in md_text


