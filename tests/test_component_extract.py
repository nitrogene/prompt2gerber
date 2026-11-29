"""Unit tests for datasheet PDF extraction and human approval workflow."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from pypdf import PdfWriter
from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.schemas.extractor import approve_component_file, draft_component_from_pdf

runner = CliRunner()


def _create_blank_pdf(pdf_path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(pdf_path, "wb") as f:
        writer.write(f)


def test_draft_component_prompt_only_and_llm(tmp_path: Path) -> None:
    """`draft_component_from_pdf` supports `--prompt-only` and mocked LLM extraction."""
    pdf_path = tmp_path / "demo.pdf"
    _create_blank_pdf(pdf_path)

    fake_reader = MagicMock()
    fake_page = MagicMock()
    fake_page.extract_text.return_value = "Pin 1 VCC 3.3V, Pin 2 GND, Package SOIC-8"
    fake_reader.pages = [fake_page]

    with patch("prompt2gerber.schemas.extractor.PdfReader", return_value=fake_reader):
        draft_none, prompt = draft_component_from_pdf(
            pdf_path=pdf_path,
            mpn="DEMO-123",
            datasheet_url="https://example.com/demo.pdf",
            prompt_only=True,
        )
        assert draft_none is None
        assert "DEMO-123" in prompt
        assert "Pin 1 VCC 3.3V" in prompt

        llm_payload = {
            "mpn": "DEMO-123",
            "manufacturer": "DemoSemi",
            "role": "Demo regulator",
            "package": "SOIC-8",
            "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
            "datasheet_url": "https://example.com/demo.pdf",
            "reviewed_by_human": True,
        }
        with patch(
            "prompt2gerber.schemas.extractor.call_openai_compatible_extractor",
            return_value=llm_payload,
        ):
            draft, _ = draft_component_from_pdf(
                pdf_path=pdf_path,
                mpn="DEMO-123",
                datasheet_url="https://example.com/demo.pdf",
                prompt_only=False,
            )

    assert draft is not None
    # Human review flag is always forced False until explicitly approved.
    assert draft.reviewed_by_human is False
    assert draft.mpn == "DEMO-123"


def test_approve_component_file_and_cli(tmp_path: Path) -> None:
    """`approve_component_file` and `components approve --yes` set `reviewed_by_human=True`."""
    draft_path = tmp_path / "draft.json"
    draft_path.write_text(
        json.dumps(
            {
                "mpn": "DEMO-123",
                "manufacturer": "DemoSemi",
                "role": "Demo IC",
                "package": "SOIC-8",
                "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                "datasheet_url": "https://example.com/demo.pdf",
                "reviewed_by_human": False,
            }
        ),
        encoding="utf-8",
    )

    dest_dir = tmp_path / "components"
    comp, out_path = approve_component_file(draft_path, dest_dir=dest_dir)
    assert comp.reviewed_by_human is True
    assert out_path == dest_dir / "demo-123.json"
    assert json.loads(out_path.read_text(encoding="utf-8"))["reviewed_by_human"] is True

    cli_dest = tmp_path / "cli_components"
    res = runner.invoke(
        app,
        ["components", "approve", str(draft_path), "--dest", str(cli_dest), "--yes"],
    )
    assert res.exit_code == 0
    assert (cli_dest / "demo-123.json").is_file()


def test_cli_components_extract_prompt_only(tmp_path: Path) -> None:
    """`prompt2gerber components extract --prompt-only` writes the prompt file."""
    pdf_path = tmp_path / "demo.pdf"
    _create_blank_pdf(pdf_path)
    prompt_out = tmp_path / "prompt.txt"

    res = runner.invoke(
        app,
        [
            "components",
            "extract",
            str(pdf_path),
            "--mpn",
            "DEMO-123",
            "--url",
            "https://example.com/demo.pdf",
            "--prompt-only",
            "--prompt-out",
            str(prompt_out),
        ],
    )
    assert res.exit_code == 0
    assert prompt_out.is_file()
    assert "DEMO-123" in prompt_out.read_text(encoding="utf-8")
