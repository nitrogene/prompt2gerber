"""Unit tests for workspace version tracking, changelog extraction, and migration audit."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from prompt2gerber import __version__
from prompt2gerber.cli import app
from prompt2gerber.migration_audit import (
    VERSION_MARKER_FILE,
    audit_workspace_migration,
    extract_relevant_changelog,
    format_update_report,
    read_workspace_tool_version,
)
from prompt2gerber.scaffolder import scaffold_project


def test_extract_relevant_changelog_between_versions() -> None:
    """`extract_relevant_changelog` selects sections newer than `from_version` up to `to_version`."""
    sample_cl = (
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "### Added\n- Unreleased feature\n\n"
        "## [0.1.9] - 2026-12-12\n\n"
        "### Added\n- Feature 0.1.9\n\n"
        "## [0.1.8] - 2026-12-11\n\n"
        "### Added\n- Feature 0.1.8\n\n"
        "## [0.1.7] - 2026-12-07\n\n"
        "### Added\n- Feature 0.1.7\n"
    )
    excerpt = extract_relevant_changelog("0.1.7", "0.1.9", changelog_text=sample_cl)
    assert "Unreleased feature" in excerpt
    assert "Feature 0.1.9" in excerpt
    assert "Feature 0.1.8" in excerpt
    assert "Feature 0.1.7" not in excerpt

    # Legacy workspace with no version marker gets Unreleased + latest release only
    legacy_excerpt = extract_relevant_changelog(None, "0.1.9", changelog_text=sample_cl)
    assert "Unreleased feature" in legacy_excerpt
    assert "Feature 0.1.9" in legacy_excerpt
    assert "Feature 0.1.8" not in legacy_excerpt


def test_audit_workspace_migration_detects_missing_diff_pairs_and_fab(tmp_path: Path) -> None:
    """`audit_workspace_migration` flags missing `fabricator_profile`, `differential_pairs`, and test points."""
    ws, _ = scaffold_project(tmp_path / "LegacyBoard", agent="claude")
    netlist = {
        "project": "LegacyBoard",
        "power_rails": ["3V3"],
        "components": [
            {"ref": "U1", "symbol": "MCU:ESP32", "footprint": "QFN-48"},
        ],
        "nets": [
            {"name": "GND", "connections": [{"ref": "U1", "pin": "1"}]},
            {"name": "3V3", "connections": [{"ref": "U1", "pin": "2"}]},
            {"name": "USB_D+", "connections": [{"ref": "U1", "pin": "3"}]},
            {"name": "USB_D-", "connections": [{"ref": "U1", "pin": "4"}]},
        ],
    }
    constraints = {
        "project": "LegacyBoard",
        "version": "0.1.0",
        "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4},
        "anchors": {},
        "plane_nets": ["GND"],
    }
    (ws / "netlist.json").write_text(json.dumps(netlist), encoding="utf-8")
    (ws / "constraints.json").write_text(json.dumps(constraints), encoding="utf-8")

    items = audit_workspace_migration(ws)
    codes = {item.code for item in items}
    assert "missing_fabricator_profile" in codes
    assert "missing_differential_pairs" in codes
    assert "missing_test_points" in codes

    report = format_update_report("0.1.6", "0.1.8", "## [0.1.8]\n- New stuff", items)
    assert report.index("=== Relevant Changelog ===") < report.index("=== Workspace Migration Audit ===")
    assert "USB_D+/USB_D-" in report


def test_cli_update_writes_version_marker_and_prints_changelog_before_audit(tmp_path: Path) -> None:
    """`prompt2gerber --update` records tool version and prints changelog before migration audit."""
    ws, _ = scaffold_project(tmp_path / "UpdateTest", agent="claude")
    # Simulate an older workspace (0.1.6) missing fabricator_profile
    (ws / VERSION_MARKER_FILE).write_text("0.1.6\n", encoding="utf-8")
    constraints = json.loads((ws / "constraints.json").read_text(encoding="utf-8"))
    constraints.pop("fabricator_profile", None)
    (ws / "constraints.json").write_text(json.dumps(constraints), encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(app, ["--update", str(ws)])
    assert result.exit_code == 0, result.output
    assert read_workspace_tool_version(ws) == __version__
    assert f"Version transition: 0.1.6 -> {__version__}" in result.output
    assert "=== Relevant Changelog ===" in result.output
    assert "=== Workspace Migration Audit ===" in result.output
    assert result.output.index("=== Relevant Changelog ===") < result.output.index("=== Workspace Migration Audit ===")
    assert "missing_fabricator_profile" in result.output
