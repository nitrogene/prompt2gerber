"""Unit tests for `prompt2gerber --init <Project> --agent <Agent>` scaffolder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.scaffolder import AGENT_ADAPTERS, scaffold_project
from prompt2gerber.schemas import BoardConstraints, Netlist, PcbManifest

runner = CliRunner()


@pytest.mark.parametrize(
    ("agent", "expected_rel_path"),
    [(name, adapter.relative_path) for name, adapter in AGENT_ADAPTERS.items()],
)
def test_scaffold_project_all_agents(tmp_path: Path, agent: str, expected_rel_path: str) -> None:
    """Every supported agent adapter creates the expected layout and valid JSON contracts."""
    target = tmp_path / "MyBoard"
    project_root, agent_file = scaffold_project(target, agent=agent)

    assert project_root == target.resolve()
    assert agent_file == project_root / expected_rel_path
    assert agent_file.is_file()
    assert "MyBoard" in agent_file.read_text(encoding="utf-8")

    for subdir in (
        "libs/symbols",
        "libs/footprints",
        "libs/components",
        "docs",
        "routing",
        "fab/gerbers",
        "fab/reports",
    ):
        assert (project_root / subdir).is_dir()

    assert (project_root / ".gitignore").is_file()
    assert (project_root / "MyBoard.kicad_pro").is_file()
    skills_dir = AGENT_ADAPTERS[agent].skills_dir
    assert (project_root / skills_dir / "datasheet-extract" / "SKILL.md").is_file()

    Netlist.model_validate(json.loads((project_root / "netlist.json").read_text(encoding="utf-8")))
    BoardConstraints.model_validate(
        json.loads((project_root / "constraints.json").read_text(encoding="utf-8"))
    )
    PcbManifest.model_validate(
        json.loads((project_root / "manifest.json").read_text(encoding="utf-8"))
    )


def test_scaffold_rejects_unknown_agent_and_non_empty_dir(tmp_path: Path) -> None:
    """Reject unknown agents and non-empty directories unless `--force` is set."""
    with pytest.raises(ValueError, match="Unsupported agent"):
        scaffold_project(tmp_path / "BoardA", agent="unknown-agent")

    board_dir = tmp_path / "BoardB"
    board_dir.mkdir()
    (board_dir / "existing.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        scaffold_project(board_dir, agent="antigravity")


def test_cli_init_command(tmp_path: Path) -> None:
    """`prompt2gerber --init <dir> --agent copilot` scaffolds cleanly via CLI."""
    target = tmp_path / "CliBoard"
    result = runner.invoke(app, ["--init", str(target), "--agent", "copilot"])
    assert result.exit_code == 0
    assert (target / ".github" / "copilot-instructions.md").is_file()
    assert (target / "netlist.json").is_file()
    vscode_mcp = target / ".vscode" / "mcp.json"
    assert vscode_mcp.is_file()
    assert json.loads(vscode_mcp.read_text(encoding="utf-8"))["servers"]["prompt2gerber"]["args"] == ["mcp"]

    agy_target = tmp_path / "AgyBoard"
    agy_res = runner.invoke(app, ["--init", str(agy_target), "--agent", "antigravity"])
    assert agy_res.exit_code == 0
    assert "prompt2gerber mcp install --agent antigravity" in agy_res.output
