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
    assert (project_root / skills_dir / "review" / "SKILL.md").is_file()
    assert (project_root / skills_dir / "review" / "scripts" / "review_tool.py").is_file()
    assert (project_root / skills_dir / "review" / "templates" / "guidelines_base.md").is_file()
    assert (project_root / "docs" / "review" / "guidelines.md").is_file()
    assert "MyBoard" in (project_root / "docs" / "review" / "guidelines.md").read_text(encoding="utf-8")
    assert f"{skills_dir}/review/SKILL.md" in agent_file.read_text(encoding="utf-8")

    Netlist.model_validate(json.loads((project_root / "netlist.json").read_text(encoding="utf-8")))
    BoardConstraints.model_validate(
        json.loads((project_root / "constraints.json").read_text(encoding="utf-8"))
    )
    PcbManifest.model_validate(
        json.loads((project_root / "manifest.json").read_text(encoding="utf-8"))
    )


def test_scaffold_rejects_unknown_agent_and_non_empty_dir(tmp_path: Path) -> None:
    """Reject unknown agents and non-empty directories."""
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
    copilot_mcp = target / ".github" / "mcp.json"
    assert copilot_mcp.is_file()
    assert json.loads(copilot_mcp.read_text(encoding="utf-8"))["mcpServers"]["prompt2gerber"]["args"] == ["mcp"]

    agy_target = tmp_path / "AgyBoard"
    agy_res = runner.invoke(app, ["--init", str(agy_target), "--agent", "antigravity"])
    assert agy_res.exit_code == 0
    assert "prompt2gerber mcp install --agent antigravity" in agy_res.output


def test_scaffolded_review_tool_end_to_end(tmp_path: Path) -> None:
    """Scaffolded `review_tool.py` supports init, generate, validate, and triage."""
    import subprocess
    import sys

    project_root, _ = scaffold_project(tmp_path / "RevBoard", agent="antigravity")
    tool = project_root / ".agents" / "skills" / "review" / "scripts" / "review_tool.py"

    subprocess.run(
        [sys.executable, str(tool), "init", "--project", "RevBoard"],
        cwd=project_root,
        check=True,
    )
    guidelines = project_root / "docs" / "review" / "guidelines.md"
    assert guidelines.is_file()

    subprocess.run([sys.executable, str(tool), "generate"], cwd=project_root, check=True)
    review_file = project_root / "docs" / "review" / "review001.md"
    assert review_file.is_file()

    # Fill placeholders so validation passes
    content = (
        review_file.read_text(encoding="utf-8")
        .replace("[Short title of your audit]", "Schematic Audit")
        .replace("[Your name / AI model]", "Reviewer")
        .replace("[Schematic & BOM / PCB Layout & Gerbers]", "Schematic & BOM")
        .replace("[Git commit hash or version]", "0.1.0")
        .replace("[🟢 Approved / 🟠 Approved with Reservations / 🔴 Rejected]", "🟠 Approved with Reservations")
        .replace("[3 to 5 sentence summary on overall health, compliance, and key priorities.]", "Solid baseline with one decoupling fix.")
        .replace("[Descriptive Title]", "Missing LDO output cap")
    )
    review_file.write_text(content, encoding="utf-8")

    subprocess.run([sys.executable, str(tool), "validate", str(review_file)], cwd=project_root, check=True)
    subprocess.run(
        [
            sys.executable,
            str(tool),
            "triage",
            str(review_file),
            "--todo-file",
            "TODO.md",
            "--apply",
            "--delete-review",
        ],
        cwd=project_root,
        check=True,
    )
    assert not review_file.exists()
    todo_txt = (project_root / "TODO.md").read_text(encoding="utf-8")
    assert "Missing LDO output cap" in todo_txt


def test_cli_update_preserves_design_files_and_custom_guidelines(tmp_path: Path) -> None:
    """`prompt2gerber --update <dir>` refreshes agent/skills without touching design contracts."""
    target = tmp_path / "ExistingBoard"
    init_res = runner.invoke(app, ["--init", str(target), "--agent", "claude"])
    assert init_res.exit_code == 0

    (target / "netlist.json").write_text('{"custom": true}\n', encoding="utf-8")
    (target / "constraints.json").write_text('{"custom": true}\n', encoding="utf-8")
    guidelines = target / "docs" / "review" / "guidelines.md"
    guidelines.write_text("# Custom guidelines\n", encoding="utf-8")
    (target / "CLAUDE.md").write_text("stale\n", encoding="utf-8")

    # Auto-detects `claude` from CLAUDE.md and preserves custom files
    upd_res = runner.invoke(app, ["--update", str(target)])
    assert upd_res.exit_code == 0
    assert "Agent adapter (claude)" in upd_res.output
    assert (target / "netlist.json").read_text(encoding="utf-8") == '{"custom": true}\n'
    assert (target / "constraints.json").read_text(encoding="utf-8") == '{"custom": true}\n'
    assert guidelines.read_text(encoding="utf-8") == "# Custom guidelines\n"
    assert "ExistingBoard" in (target / "CLAUDE.md").read_text(encoding="utf-8")

    # Rejects --force CLI flag
    force_res = runner.invoke(app, ["--init", str(target), "--force"])
    assert force_res.exit_code != 0
