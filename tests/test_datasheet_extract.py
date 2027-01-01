"""Unit tests for deterministic PDF datasheet extraction & local page rendering (`datasheet_extract.py`)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.datasheet_extract import (
    ExtractedTable,
    RenderedPageResult,
    crosscheck_easyeda2kicad,
    extract_datasheet_info,
    locate_datasheet_sections,
    parse_pin_candidates_from_tables,
    render_datasheet_page_png,
)
from prompt2gerber.mcp_server import handle_mcp_request

runner = CliRunner()


def test_locate_datasheet_sections_and_scanned_warning(tmp_path: Path) -> None:
    """`locate_datasheet_sections` ranks target sections and flags low-text scanned PDFs."""
    pdf_path = tmp_path / "demo.pdf"
    pdf_path.write_bytes(b"%PDF-1.7\n%%EOF")

    pages = [
        "ACME1234 3A Buck Converter. Features: 4.5V to 28V input. Ordering Information and Device Comparison.",
        "Pin Configuration and Pin Functions. Pin Name Pin No Description. 1 VIN 2 GND 3 SW 4 FB.",
        "Absolute Maximum Ratings and ESD Ratings. Storage temperature -65C to 150C.",
        "Recommended Operating Conditions and Electrical Characteristics. Supply voltage 4.5V-28V.",
        "Typical Application Circuit and PCB Layout Guidelines for decoupling capacitors.",
        "Package Outline, Mechanical Data and Recommended Land Pattern for SOIC-8.",
    ]
    page_map = locate_datasheet_sections(pdf_path, pages_text=pages)
    assert page_map.page_count == 6
    assert len(page_map.sha256) == 64
    assert page_map.scanned_warning is False
    assert page_map.sections["pinout"][0].page == 2
    assert page_map.sections["abs_max"][0].page == 3
    assert page_map.sections["operating"][0].page == 4
    assert page_map.sections["typical_app"][0].page == 5
    assert page_map.sections["package"][0].page == 6
    assert page_map.sections["ordering"][0].page == 1

    # Scanned / image-only PDF -> scanned_warning=True
    scanned_map = locate_datasheet_sections(pdf_path, pages_text=["", "   ", "p3"])
    assert scanned_map.scanned_warning is True
    assert scanned_map.avg_chars_per_page < 10.0


def test_parse_pin_candidates_from_tables_with_citations() -> None:
    """`parse_pin_candidates_from_tables` extracts pins (including multi-pin rows) with page citations."""
    tables = [
        # Non-pinout table should be ignored
        ExtractedTable(
            page=3,
            headers=["Parameter", "Min", "Max", "Unit"],
            rows=[["VIN", "4.5", "28", "V"]],
        ),
        # Pinout table
        ExtractedTable(
            page=2,
            headers=["Pin No.", "Pin Name", "I/O", "Description"],
            rows=[
                ["1", "VIN", "P", "Power supply input"],
                ["2, 4", "GND", "G", "Ground reference"],
                ["3", "SW", "O", "Switch node output"],
                ["EP", "PAD", "G", "Exposed thermal pad"],
            ],
        ),
    ]
    pins = parse_pin_candidates_from_tables(tables)
    by_num = {p.number: p for p in pins}
    assert set(by_num) == {"1", "2", "4", "3", "EP"}
    assert by_num["1"].name == "VIN"
    assert by_num["1"].type_hint == "P"
    assert by_num["1"].cite.page == 2
    assert "VIN" in (by_num["1"].cite.quote or "")
    assert by_num["2"].name == "GND"
    assert by_num["4"].name == "GND"
    assert by_num["EP"].name == "PAD"


def test_extract_datasheet_info_cli_and_mcp(tmp_path: Path) -> None:
    """`extract_datasheet_info`, CLI `components extract`, and MCP `datasheet_extract` work end-to-end."""
    pdf_path = tmp_path / "ACME1234.pdf"
    pdf_path.write_bytes(b"%PDF-1.7\n%%EOF")
    fake_pages = [
        "Cover ACME1234 " + ("x" * 100),
        "Pin Configuration and Pin Functions. 1 VIN 2 GND " + ("y" * 100),
    ]
    fake_tables = [
        ExtractedTable(
            page=2,
            headers=["Pin", "Name", "Description"],
            rows=[["1", "VIN", "Input supply"], ["2", "GND", "Ground"]],
        )
    ]

    with (
        patch("prompt2gerber.datasheet_extract.extract_pdf_pages", return_value=fake_pages),
        patch(
            "prompt2gerber.datasheet_extract.extract_tables_from_pages",
            return_value=(fake_tables, []),
        ),
    ):
        report = extract_datasheet_info(pdf_path, mpn="ACME1234")
        assert report.mpn == "ACME1234"
        assert len(report.pin_candidates) == 2
        assert report.pin_candidates[0].cite.page == 2

        cli_res = runner.invoke(
            app, ["components", "extract", "--pdf", str(pdf_path), "--json"]
        )
        assert cli_res.exit_code == 0
        cli_payload = json.loads(cli_res.stdout)
        assert cli_payload["page_count"] == 2
        assert len(cli_payload["pin_candidates"]) == 2

        mcp_resp = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "datasheet_extract",
                    "arguments": {"pdf_path": str(pdf_path), "workspace": str(tmp_path)},
                },
            }
        )
        assert mcp_resp is not None
        assert mcp_resp["result"]["isError"] is False
        mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])
        assert len(mcp_payload["pin_candidates"]) == 2


def test_render_datasheet_page_png_cli_and_mcp(tmp_path: Path) -> None:
    """`render_datasheet_page_png` falls back to `pdftoppm`, and CLI/MCP expose it cleanly."""
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.7\n%%EOF")

    def _fake_pdftoppm(cmd: list[str], **_kwargs: object) -> object:
        # Write a fake PNG at `<prefix>-2.png`
        prefix = Path(cmd[-1])
        (prefix.parent / f"{prefix.name}-2.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return type("Proc", (), {"returncode": 0, "stderr": ""})()

    with (
        patch.dict("sys.modules", {"pypdfium2": None}),
        patch("prompt2gerber.datasheet_extract.shutil.which", return_value="/usr/bin/pdftoppm"),
        patch("prompt2gerber.datasheet_extract.subprocess.run", side_effect=_fake_pdftoppm),
    ):
        res = render_datasheet_page_png(pdf_path, 2, output_dir=tmp_path / "renders", dpi=150)
    assert res.page == 2
    assert res.dpi == 150
    assert Path(res.image_path).is_file()

    # CLI & MCP wiring (mocking render_datasheet_page_png)
    fake_render = RenderedPageResult(
        pdf_path=str(pdf_path),
        page=3,
        dpi=150,
        image_path=str(tmp_path / "renders" / "sample_p3_dpi150.png"),
        width_px=1200,
        height_px=1600,
    )
    with patch("prompt2gerber.datasheet_extract.render_datasheet_page_png", return_value=fake_render):
        cli_res = runner.invoke(
            app, ["components", "render-page", "--pdf", str(pdf_path), "--page", "3", "--json"]
        )
        assert cli_res.exit_code == 0
        assert json.loads(cli_res.stdout)["page"] == 3

        mcp_resp = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {
                    "name": "datasheet_render_page",
                    "arguments": {"pdf_path": str(pdf_path), "page": 3, "dpi": 150},
                },
            }
        )
        assert mcp_resp is not None
        assert mcp_resp["result"]["isError"] is False
        assert json.loads(mcp_resp["result"]["content"][0]["text"])["width_px"] == 1200


def test_crosscheck_easyeda2kicad_validation_and_missing_binary() -> None:
    """`crosscheck_easyeda2kicad` validates LCSC ID format and gracefully reports missing binary."""
    with pytest.raises(ValueError, match="Invalid LCSC part ID"):
        crosscheck_easyeda2kicad("INVALID")

    with patch("prompt2gerber.datasheet_extract.shutil.which", return_value=None):
        res = crosscheck_easyeda2kicad("C2040")
    assert res["available"] is False
    assert res["lcsc_id"] == "C2040"
