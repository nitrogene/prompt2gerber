"""Unit tests for structured `reference_circuits` verification and side-by-side human review (Lot 3)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.component_verify import verify_component
from prompt2gerber.datasheet_extract import RenderedPageResult
from prompt2gerber.datasheet_review import build_component_review
from prompt2gerber.mcp_server import handle_mcp_request
from prompt2gerber.schemas.component_db import (
    ComponentDefinition,
    ComponentPin,
    DatasheetCitation,
    ReferenceCircuit,
    ReferenceCircuitNet,
    ReferenceCircuitPart,
)

runner = CliRunner()


def _write_mod(tmp_path: Path, lib: str, name: str, pad_nums: list[str]) -> Path:
    pretty = tmp_path / "libs" / "footprints" / f"{lib}.pretty"
    pretty.mkdir(parents=True, exist_ok=True)
    pad_lines = "\n".join(
        f'  (pad "{pn}" smd rect (at {i} 0) (size 0.5 0.5) (layers "F.Cu"))'
        for i, pn in enumerate(pad_nums, start=1)
    )
    mod_path = pretty / f"{name}.kicad_mod"
    mod_path.write_text(f'(footprint "{name}"\n{pad_lines}\n)\n', encoding="utf-8")
    return mod_path


def _make_ldo_with_reference_circuit() -> ComponentDefinition:
    return ComponentDefinition(
        mpn="DEMO-LDO-3V3",
        manufacturer="Acme",
        role="ldo",
        package="SOT-223-3",
        footprint="Local:SOT-223-3",
        datasheet_url="https://example.com/demo-ldo.pdf",
        verification_tier="human_verified",
        pins=[
            ComponentPin(number="1", name="GND", type="power_in", cite=DatasheetCitation(page=3, quote="1 GND Ground")),
            ComponentPin(number="2", name="VOUT", type="power_out", cite=DatasheetCitation(page=3, quote="2 VOUT Output")),
            ComponentPin(number="3", name="VIN", type="power_in", cite=DatasheetCitation(page=3, quote="3 VIN Input")),
        ],
        reference_circuits=[
            ReferenceCircuit(
                id="typical_3v3",
                title="Typical 5V to 3.3V LDO Application",
                source=DatasheetCitation(page=9, figure="Figure 12: Typical Application Circuit"),
                conditions={"vin_v": 5.0, "vout_v": 3.3},
                parts=[
                    ReferenceCircuitPart(ref="CIN", kind="capacitor", value="10uF"),
                    ReferenceCircuitPart(ref="COUT", kind="capacitor", value="22uF"),
                ],
                nets=[
                    ReferenceCircuitNet(name="VIN", connections=["U1.3", "CIN.1"]),
                    ReferenceCircuitNet(name="VOUT", connections=["U1.VOUT", "COUT.1"]),
                    ReferenceCircuitNet(name="GND", connections=["U1.1", "CIN.2", "COUT.2"]),
                ],
            )
        ],
    )


def test_verify_reference_circuits_valid_and_inconsistent(tmp_path: Path) -> None:
    """`verify_component` validates `reference_circuits` nodes, parts, IC pins, and 2-terminal connectivity."""
    _write_mod(tmp_path, "Local", "SOT-223-3", ["1", "2", "3"])
    good = _make_ldo_with_reference_circuit()

    res_ok = verify_component(good, fp_dirs=[tmp_path], has_kicad_libs=False)
    assert res_ok.status == "green"
    assert res_ok.reference_circuits_checked is True

    # Broken reference circuit: unknown IC pin U1.99, undeclared part R9, orphan part C_ORPHAN, shorted 2-pin C_SHORT
    bad = good.model_copy(
        update={
            "reference_circuits": [
                ReferenceCircuit(
                    id="broken_rc",
                    source=DatasheetCitation(page=9),
                    parts=[
                        ReferenceCircuitPart(ref="C_ORPHAN", kind="capacitor", value="100nF"),
                        ReferenceCircuitPart(ref="C_SHORT", kind="capacitor", value="10uF"),
                    ],
                    nets=[
                        ReferenceCircuitNet(name="VIN", connections=["U1.99", "R9.1", "C_SHORT.1", "C_SHORT.2"]),
                    ],
                )
            ]
        }
    )
    res_bad = verify_component(bad, fp_dirs=[tmp_path], has_kicad_libs=False)
    assert res_bad.status == "red"
    msgs = [f.message for f in res_bad.findings if f.check == "reference_circuit"]
    assert any("unknown IC pin 'U1.99'" in m for m in msgs)
    assert any("undeclared part 'R9'" in m for m in msgs)
    assert any("part 'C_ORPHAN'" in m and "not connected" in m for m in msgs)
    assert any("2-terminal part 'C_SHORT'" in m for m in msgs)
    assert any("neither `figure` nor `quote`" in m for m in msgs)


def test_build_component_review_html_discrepancies_first_cli_and_mcp(tmp_path: Path) -> None:
    """Side-by-side HTML review shows discrepancies first, embeds rendered PNGs, and works via CLI & MCP."""
    _write_mod(tmp_path, "Local", "SOT-223-3", ["1", "2", "3"])
    comp = _make_ldo_with_reference_circuit().model_copy(update={"verification_tier": "ai_extracted"})

    fake_pdf = tmp_path / "demo-ldo.pdf"
    fake_pdf.write_bytes(b"%PDF-1.7\n%%EOF")
    fake_png = tmp_path / "p9.png"
    fake_png.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")
    fake_render = RenderedPageResult(
        pdf_path=str(fake_pdf),
        page=9,
        dpi=150,
        image_path=str(fake_png),
        width_px=800,
        height_px=1000,
    )

    html_out = tmp_path / "review.html"
    fake_pages = [
        "",
        "",
        "1 GND Ground\n2 VOUT Output\n3 VIN Input",
        "",
        "",
        "",
        "",
        "",
        "Figure 12: Typical Application Circuit",
    ]
    with (
        patch("prompt2gerber.datasheet_review.render_datasheet_page_png", return_value=fake_render),
        patch("prompt2gerber.datasheet_extract.extract_pdf_pages", return_value=fake_pages),
    ):
        bundle = build_component_review(
            comp,
            workspace_dir=tmp_path,
            datasheet_path=fake_pdf,
            render_figures=True,
            write_html=True,
            html_out=html_out,
        )

    assert bundle.mpn == "DEMO-LDO-3V3"
    assert bundle.status == "amber"
    assert bundle.cited_pages == [9, 3]  # reference_circuits page prioritized first
    assert len(bundle.rendered_figures) == 2
    assert html_out.is_file()
    html_text = html_out.read_text(encoding="utf-8")
    assert "Discrepancies &amp; Verification Findings" in html_text
    assert "data:image/png;base64," in html_text
    assert "typical_3v3" in html_text
    # Discrepancies section must appear before Extracted Definition
    assert html_text.index("Discrepancies &amp; Verification Findings") < html_text.index("Extracted Definition")

    # CLI & MCP on a draft file
    draft_path = tmp_path / "demo.draft.json"
    draft_path.write_text(
        json.dumps(comp.model_dump(mode="json", exclude_none=True), indent=2),
        encoding="utf-8",
    )
    cli_res = runner.invoke(
        app, ["components", "review", str(draft_path), "--no-render", "--json"]
    )
    assert cli_res.exit_code == 0
    cli_payload = json.loads(cli_res.stdout)
    assert cli_payload["mpn"] == "DEMO-LDO-3V3"
    assert cli_payload["cited_pages"] == [9, 3]

    mcp_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "component_review",
                "arguments": {
                    "file_path": str(draft_path),
                    "render_figures": False,
                    "workspace": str(tmp_path),
                },
            },
        }
    )
    assert mcp_resp is not None
    assert mcp_resp["result"]["isError"] is False
    mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert mcp_payload["mpn"] == "DEMO-LDO-3V3"
    assert mcp_payload["status"] in ("amber", "green")
