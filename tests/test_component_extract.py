"""Unit tests for human approval of complex component JSON drafts."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.schemas.component_db import approve_component_file

runner = CliRunner()


def test_approve_component_file_and_cli(tmp_path: Path) -> None:
    """`approve_component_file` and `components approve --yes` set `verification_tier='human_verified'`."""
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
                "verification_tier": "ai_extracted",
            }
        ),
        encoding="utf-8",
    )

    dest_dir = tmp_path / "components"
    comp, out_path = approve_component_file(draft_path, dest_dir=dest_dir)
    assert comp.verification_tier == "human_verified"
    assert out_path == dest_dir / "demo-123.json"
    assert json.loads(out_path.read_text(encoding="utf-8"))["verification_tier"] == "human_verified"

    cli_dest = tmp_path / "cli_components"
    res = runner.invoke(
        app,
        ["components", "approve", str(draft_path), "--dest", str(cli_dest), "--yes"],
    )
    assert res.exit_code == 0
    assert (cli_dest / "demo-123.json").is_file()
