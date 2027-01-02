"""Unit tests for deterministic component catalog verification (`component_verify.py` & CLI)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.component_lookup import DatasheetFetchResult
from prompt2gerber.component_verify import verify_component, verify_component_catalog
from prompt2gerber.schemas.component_db import ComponentDefinition, ComponentPin

runner = CliRunner()


def _write_mod(tmp_path: Path, lib: str, name: str, pad_nums: list[str]) -> Path:
    pretty = tmp_path / f"{lib}.pretty"
    pretty.mkdir(parents=True, exist_ok=True)
    pad_lines = "\n".join(
        f'  (pad "{pn}" smd rect (at {i} 0) (size 0.5 0.5) (layers "F.Cu"))'
        for i, pn in enumerate(pad_nums, start=1)
    )
    mod_path = pretty / f"{name}.kicad_mod"
    mod_path.write_text(f'(footprint "{name}"\n{pad_lines}\n)\n', encoding="utf-8")
    return mod_path


def test_verify_component_green_amber_and_red(tmp_path: Path) -> None:
    """`verify_component` classifies Green, Amber, and Red deterministically."""
    _write_mod(tmp_path, "Local", "SOIC-4", ["1", "2", "3", "4"])
    _write_mod(tmp_path, "Local", "QFN-4-EP", ["1", "2", "3", "4", "5"])

    # 1. Green: reviewed, matching pads, valid ratings, HTTPS URL
    green_comp = ComponentDefinition(
        mpn="GOOD-IC-1",
        manufacturer="Acme",
        role="regulator",
        package="SOIC-4",
        footprint="Local:SOIC-4",
        symbol="Regulator_Linear:GOOD1",
        datasheet_url="https://example.com/good1.pdf",
        verification_tier="human_verified",
        ratings={"vin_min_v": 3.0, "vin_max_v": 28.0, "iout_max_a": 2.0},
        pins=[
            ComponentPin(number="1", name="VIN", type="power_in"),
            ComponentPin(number="2", name="GND", type="power_in"),
            ComponentPin(number="3", name="EN", type="input"),
            ComponentPin(number="4", name="VOUT", type="power_out"),
        ],
    )
    res_green = verify_component(green_comp, fp_dirs=[tmp_path], has_kicad_libs=False)
    assert res_green.status == "green"
    assert res_green.footprint_checked is True
    assert not res_green.findings

    # 2. Amber: unreviewed + undeclared thermal pad "5" in footprint
    amber_comp = green_comp.model_copy(
        update={"mpn": "AMBER-IC-1", "footprint": "Local:QFN-4-EP", "verification_tier": "ai_extracted"}
    )
    res_amber = verify_component(amber_comp, fp_dirs=[tmp_path], has_kicad_libs=False)
    assert res_amber.status == "amber"
    checks = {f.check for f in res_amber.findings}
    assert "footprint" in checks
    assert "review_status" in checks

    # 3. Red: duplicate pin, missing pad in footprint, inverted ratings, negative current, private IP URL
    red_comp = ComponentDefinition(
        mpn="BAD-IC-1",
        manufacturer="Acme",
        role="regulator",
        package="SOIC-4",
        footprint="Local:SOIC-4",
        symbol="NoColonSymbol",
        datasheet_url="https://127.0.0.1/bad.pdf",
        verification_tier="human_verified",
        ratings={"vin_min_v": 20.0, "vin_max_v": 5.0, "iout_max_a": -1.0},
        pins=[
            ComponentPin(number="1", name="VIN", type="power_in"),
            ComponentPin(number="1", name="DUP", type="power_in"),
            ComponentPin(number="9", name="MISSING", type="output"),
        ],
    )
    res_red = verify_component(red_comp, fp_dirs=[tmp_path], has_kicad_libs=False)
    assert res_red.status == "red"
    error_checks = {f.check for f in res_red.findings if f.severity == "error"}
    assert {"pins", "footprint", "symbol", "ratings", "datasheet"} <= error_checks


def test_verify_component_symbol_and_live_url_checks(tmp_path: Path) -> None:
    """`verify_component` cross-checks KiCad symbol pins and optional `--check-urls` PDF fetch."""
    _write_mod(tmp_path, "Local", "SOIC-2", ["1", "2"])
    comp = ComponentDefinition(
        mpn="SYM-IC-1",
        manufacturer="Acme",
        role="ic",
        package="SOIC-2",
        footprint="Local:SOIC-2",
        symbol="Custom:SYM1",
        datasheet_url="https://example.com/sym1.pdf",
        verification_tier="human_verified",
        pins=[
            ComponentPin(number="1", name="IN", type="input"),
            ComponentPin(number="2", name="OUT", type="output"),
        ],
    )
    fake_sym_pins = [
        type("Pin", (), {"number": "1", "name": "IN"})(),
        type("Pin", (), {"number": "2", "name": "OUT"})(),
    ]
    fake_ds = DatasheetFetchResult(
        mpn="SYM-IC-1",
        url="https://example.com/sym1.pdf",
        local_path=str(tmp_path / "sym1.pdf"),
        size_bytes=1024,
        sha256="a" * 64,
        cached=False,
        valid_pdf=True,
        page_count=4,
    )
    with (
        patch("prompt2gerber.component_verify.get_symbol_pins", return_value=fake_sym_pins),
        patch("prompt2gerber.component_verify.fetch_datasheet_secure", return_value=fake_ds),
    ):
        res_ok = verify_component(
            comp, fp_dirs=[tmp_path], has_kicad_libs=True, check_urls=True
        )
    assert res_ok.status == "green"
    assert res_ok.symbol_checked is True
    assert res_ok.datasheet_checked is True

    # Missing pin in KiCad symbol + failed datasheet download -> Red
    with (
        patch("prompt2gerber.component_verify.get_symbol_pins", return_value=[fake_sym_pins[0]]),
        patch(
            "prompt2gerber.component_verify.fetch_datasheet_secure",
            side_effect=ValueError("404 Not Found"),
        ),
    ):
        res_fail = verify_component(
            comp, fp_dirs=[tmp_path], has_kicad_libs=True, check_urls=True
        )
    assert res_fail.status == "red"
    err_checks = {f.check for f in res_fail.findings if f.severity == "error"}
    assert {"symbol", "datasheet"} <= err_checks


def test_cli_components_verify_json_and_strict_exit_codes(tmp_path: Path) -> None:
    """`prompt2gerber components verify` emits JSON and enforces exit codes for Red / `--strict`."""
    report = verify_component_catalog(mpn_filter="TPS54331DR", workspace_dir=tmp_path)
    assert report.total >= 1
    assert report.red == 0

    cli_ok = runner.invoke(
        app, ["components", "verify", "--mpn", "TPS54331DR", "--workspace", str(tmp_path), "--json"]
    )
    assert cli_ok.exit_code == 0
    payload = json.loads(cli_ok.stdout)
    assert payload["red"] == 0
    assert any(
        r["mpn"] == "TPS54331DR"
        and (
            r["status"] == "green"
            or (
                r["status"] == "amber"
                and r["findings"]
                and all(
                    f["severity"] == "warning" and f["check"] == "symbol" and "not found" in f["message"]
                    for f in r["findings"]
                )
            )
        )
        for r in payload["results"]
    )

    # Workspace unreviewed component -> exit 0 without --strict, exit 1 with --strict
    ws_comp = tmp_path / "libs" / "components"
    ws_comp.mkdir(parents=True)
    (ws_comp / "draft.json").write_text(
        json.dumps(
            {
                "mpn": "UNREV-VERIFY-1",
                "manufacturer": "Acme",
                "role": "ic",
                "package": "SOIC-8",
                "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                "datasheet_url": "https://example.com/u1.pdf",
                "verification_tier": "ai_extracted",
                "pins": [{"number": "1", "name": "VCC", "type": "power_in"}],
            }
        ),
        encoding="utf-8",
    )
    cli_amber = runner.invoke(
        app, ["components", "verify", "--mpn", "UNREV-VERIFY-1", "--workspace", str(tmp_path)]
    )
    assert cli_amber.exit_code == 0
    assert "[AMBER]" in cli_amber.stdout

    cli_strict = runner.invoke(
        app,
        [
            "components",
            "verify",
            "--mpn",
            "UNREV-VERIFY-1",
            "--workspace",
            str(tmp_path),
            "--strict",
        ],
    )
    assert cli_strict.exit_code == 1


def test_verify_component_llm_crosscheck_amber_and_mismatch(tmp_path: Path) -> None:
    """Optional `--llm` cross-check attaches page-cited diffs and escalates mismatches to Red."""
    from prompt2gerber.component_verify import cross_check_component_with_llm

    _write_mod(tmp_path, "Local", "SOIC-4", ["1", "2", "3", "4"])
    comp = ComponentDefinition(
        mpn="LLM-CHECK-1",
        manufacturer="Acme",
        role="regulator",
        package="SOIC-4",
        footprint="Local:SOIC-4",
        datasheet_url="https://example.com/llm1.pdf",
        verification_tier="ai_extracted",
        pins=[ComponentPin(number="1", name="VIN", type="power_in")],
    )
    fake_pdf = tmp_path / "LLM-CHECK-1.pdf"
    fake_pdf.write_bytes(b"%PDF-1.7\nLLM-CHECK-1 Pin 1 VIN Pin 2 GND Page 4\n%%EOF")

    base = verify_component(comp, fp_dirs=[tmp_path], has_kicad_libs=False)
    assert base.status == "amber"

    seen_prompts: list[str] = []

    def _mock_llm(_sys: str, usr: str) -> dict:
        seen_prompts.append(usr)
        return {
            "verdict": "mismatch",
            "summary": "Pin 2 GND missing from JSON",
            "issues": [{"field": "pins", "detail": "Pin 2 GND not declared", "page_hint": "Page 4"}],
        }

    checked = cross_check_component_with_llm(
        comp, base, llm_client=_mock_llm, datasheet_path=fake_pdf
    )
    assert checked.llm_checked is True
    assert checked.status == "red"
    assert "Pin 2 GND missing" in (checked.llm_summary or "")
    assert any("Page 4" in f.message and f.check == "llm_crosscheck" for f in checked.findings)
    assert "LLM-CHECK-1 Pin 1 VIN" in seen_prompts[0]


def test_verify_component_sha256_drift_and_invalid_hash(tmp_path: Path) -> None:
    """`verify_component` validates `datasheet_sha256` format and detects PDF revision drift."""
    import hashlib

    _write_mod(tmp_path, "Local", "SOIC-2", ["1", "2"])
    pdf_bytes = b"%PDF-1.7\nrevision 1\n%%EOF"
    pdf_path = tmp_path / "HASH-IC.pdf"
    pdf_path.write_bytes(pdf_bytes)
    good_hash = hashlib.sha256(pdf_bytes).hexdigest()

    base = ComponentDefinition(
        mpn="HASH-IC",
        manufacturer="Acme",
        role="ic",
        package="SOIC-2",
        footprint="Local:SOIC-2",
        datasheet_url="https://example.com/hash.pdf",
        datasheet_sha256=good_hash,
        verification_tier="human_verified",
        pins=[
            ComponentPin(number="1", name="VIN", type="power_in"),
            ComponentPin(number="2", name="GND", type="power_in"),
        ],
    )
    res_ok = verify_component(base, fp_dirs=[tmp_path], has_kicad_libs=False, datasheet_path=pdf_path)
    assert res_ok.status == "green"
    assert res_ok.datasheet_checked is True

    # Simulate PDF revision drift -> Amber warning
    drifted = base.model_copy(update={"datasheet_sha256": "0" * 64})
    res_drift = verify_component(drifted, fp_dirs=[tmp_path], has_kicad_libs=False, datasheet_path=pdf_path)
    assert res_drift.status == "amber"
    assert any(f.check == "datasheet" and "drift" in f.message.lower() for f in res_drift.findings)

    # Malformed hash -> Red error
    bad_hash = base.model_copy(update={"datasheet_sha256": "not-a-sha256"})
    res_bad = verify_component(bad_hash, fp_dirs=[tmp_path], has_kicad_libs=False, datasheet_path=pdf_path)
    assert res_bad.status == "red"
    assert any(f.check == "datasheet" and f.severity == "error" for f in res_bad.findings)


def test_verify_component_symbol_pin_name_aliases_and_package_count(tmp_path: Path) -> None:
    """Symbol pin-name check accepts aliases (`VI`/`VIN`) and flags swaps (`GND` vs `VIN`), plus package count."""
    _write_mod(tmp_path, "Local", "SOT-223-3", ["1", "2", "3", "4"])
    comp = ComponentDefinition(
        mpn="LDO-ALIAS-1",
        manufacturer="Acme",
        role="ldo",
        package="SOT-223-3",
        footprint="Local:SOT-223-3",
        symbol="Regulator_Linear:LDO1",
        datasheet_url="https://example.com/ldo1.pdf",
        verification_tier="human_verified",
        pins=[
            ComponentPin(number="1", name="GND", type="power_in"),
            ComponentPin(number="2", name="VOUT", type="power_out"),
            ComponentPin(number="3", name="VIN", type="power_in"),
            ComponentPin(number="4", name="TAB", type="power_out"),
        ],
    )
    alias_sym_pins = [
        type("Pin", (), {"number": "1", "name": "VSS"})(),
        type("Pin", (), {"number": "2", "name": "VO"})(),
        type("Pin", (), {"number": "3", "name": "VI"})(),
        type("Pin", (), {"number": "4", "name": "VOUT"})(),
    ]
    with patch("prompt2gerber.component_verify.get_symbol_pins", return_value=alias_sym_pins):
        res_alias = verify_component(comp, fp_dirs=[tmp_path], has_kicad_libs=True)
    # Pin 4 TAB vs VOUT is a benign mismatch only if not alias; let's check pins 1-3 matched cleanly
    mismatches = [f.message for f in res_alias.findings if f.check == "symbol"]
    assert not any("Pin 1" in m or "Pin 2" in m or "Pin 3" in m for m in mismatches)

    # Swapped pin 1 (DB=GND vs symbol=VI) -> warning
    swapped_sym_pins = [
        type("Pin", (), {"number": "1", "name": "VI"})(),
        type("Pin", (), {"number": "2", "name": "VO"})(),
        type("Pin", (), {"number": "3", "name": "GND"})(),
        type("Pin", (), {"number": "4", "name": "TAB"})(),
    ]
    with patch("prompt2gerber.component_verify.get_symbol_pins", return_value=swapped_sym_pins):
        res_swap = verify_component(comp, fp_dirs=[tmp_path], has_kicad_libs=True)
    assert res_swap.status == "amber"
    assert any("Pin 1 name mismatch" in f.message for f in res_swap.findings)

    # Package pin-count mismatch (SOIC-8 with only 4 pins) -> warning
    bad_pkg = comp.model_copy(update={"package": "SOIC-8", "symbol": None})
    res_pkg = verify_component(bad_pkg, fp_dirs=[tmp_path], has_kicad_libs=False)
    assert res_pkg.status == "amber"
    assert any(f.check == "package" and "implies 8 pins" in f.message for f in res_pkg.findings)


def test_verify_component_citations_structure_and_pdf_pages(tmp_path: Path) -> None:
    """`verify_component` validates pin citations structurally and against extracted PDF page text."""
    from prompt2gerber.schemas.component_db import DatasheetCitation

    _write_mod(tmp_path, "Local", "SOIC-2", ["1", "2"])
    pdf_path = tmp_path / "CITE-IC.pdf"
    pdf_path.write_bytes(b"%PDF-1.7\n%%EOF")

    comp_ok = ComponentDefinition(
        mpn="CITE-IC",
        manufacturer="Acme",
        role="ic",
        package="SOIC-2",
        footprint="Local:SOIC-2",
        datasheet_url="https://example.com/cite.pdf",
        verification_tier="human_verified",
        pins=[
            ComponentPin(
                number="1",
                name="VIN",
                type="power_in",
                cite=DatasheetCitation(page=2, quote="1  VIN  Supply input voltage"),
            ),
            ComponentPin(
                number="2",
                name="GND",
                type="power_in",
                cite=DatasheetCitation(page=2, quote="2  GND  Ground reference"),
            ),
        ],
    )
    fake_pages = [
        "Cover page",
        "Pin Configuration: 1 VIN Supply input voltage. 2 GND Ground reference.",
    ]
    with patch("prompt2gerber.component_verify._extract_pdf_pages_text", return_value=fake_pages):
        res_ok = verify_component(comp_ok, fp_dirs=[tmp_path], has_kicad_libs=False, datasheet_path=pdf_path)
    assert res_ok.status == "green"
    assert res_ok.citations_checked is True

    # Hallucinated quote not on page 2 + out-of-range page 99 -> Red
    comp_bad = comp_ok.model_copy(
        update={
            "pins": [
                ComponentPin(
                    number="1",
                    name="VIN",
                    type="power_in",
                    cite=DatasheetCitation(page=2, quote="1 VIN Hallucinated text"),
                ),
                ComponentPin(
                    number="2",
                    name="GND",
                    type="power_in",
                    cite=DatasheetCitation(page=99, quote="2 GND Ground reference"),
                ),
            ]
        }
    )
    with patch("prompt2gerber.component_verify._extract_pdf_pages_text", return_value=fake_pages):
        res_bad = verify_component(comp_bad, fp_dirs=[tmp_path], has_kicad_libs=False, datasheet_path=pdf_path)
    assert res_bad.status == "red"
    cite_errors = [f.message for f in res_bad.findings if f.check == "citation" and f.severity == "error"]
    assert any("not found verbatim" in m for m in cite_errors)
    assert any("only has 2 page(s)" in m for m in cite_errors)


def test_cli_components_approve_blocks_red_and_mcp_component_verify(tmp_path: Path) -> None:
    """`components approve` refuses RED drafts even with `--yes`, and MCP `component_verify` works on drafts."""
    from prompt2gerber.mcp_server import handle_mcp_request

    red_draft = tmp_path / "bad.draft.json"
    red_draft.write_text(
        json.dumps(
            {
                "mpn": "RED-DRAFT-1",
                "manufacturer": "Acme",
                "role": "regulator",
                "package": "SOIC-4",
                "footprint": "InvalidNoColon",
                "datasheet_url": "https://example.com/red.pdf",
                "verification_tier": "ai_extracted",
                "pins": [{"number": "1", "name": "VIN", "type": "power_in"}],
            }
        ),
        encoding="utf-8",
    )
    dest_dir = tmp_path / "installed"
    res_block = runner.invoke(
        app, ["components", "approve", str(red_draft), "--dest", str(dest_dir), "--yes"]
    )
    assert res_block.exit_code == 1
    assert not dest_dir.exists()

    # MCP component_verify on the same draft returns Red
    mcp_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 42,
            "method": "tools/call",
            "params": {
                "name": "component_verify",
                "arguments": {"file_path": str(red_draft), "workspace": str(tmp_path)},
            },
        }
    )
    assert mcp_resp is not None
    assert mcp_resp["result"]["isError"] is False
    mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert mcp_payload["mpn"] == "RED-DRAFT-1"
    assert mcp_payload["status"] == "red"

    # Valid draft succeeds with approve
    good_draft = tmp_path / "good.draft.json"
    good_draft.write_text(
        json.dumps(
            {
                "mpn": "GOOD-DRAFT-1",
                "manufacturer": "Acme",
                "role": "regulator",
                "package": "SOIC-8",
                "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                "datasheet_url": "https://example.com/good.pdf",
                "verification_tier": "ai_extracted",
                "pins": [{"number": str(i), "name": f"P{i}", "type": "passive"} for i in range(1, 9)],
            }
        ),
        encoding="utf-8",
    )
    res_ok = runner.invoke(
        app, ["components", "approve", str(good_draft), "--dest", str(dest_dir), "--yes"]
    )
    assert res_ok.exit_code == 0
    assert (dest_dir / "good-draft-1.json").is_file()


