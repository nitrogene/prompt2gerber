"""Tests for PCB fabricator profiles, scaffolding, and constraint validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.engines.placer.annealer import find_fixed_constraint_conflicts
from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot, ComponentGeometry
from prompt2gerber.fabricators import apply_fabricator_profile, get_fabricator_profile
from prompt2gerber.scaffolder import scaffold_project
from prompt2gerber.schemas import BoardConstraints


def test_get_fabricator_profile_and_unknown() -> None:
    jlcpcb = get_fabricator_profile("JLCPCB")
    assert jlcpcb.name == "jlcpcb"
    assert jlcpcb.min_track_width_mm == pytest.approx(0.127)

    jlcpcb_hdi = get_fabricator_profile("jlcpcb-hdi")
    assert jlcpcb_hdi.min_track_width_mm == pytest.approx(0.09)
    assert jlcpcb_hdi.min_via_drill_mm == pytest.approx(0.15)
    assert jlcpcb_hdi.min_via_diameter_mm == pytest.approx(0.25)

    pcbway = get_fabricator_profile("pcbway")
    assert pcbway.min_clearance_mm == pytest.approx(0.15)

    oshpark = get_fabricator_profile("oshpark")
    assert oshpark.min_edge_clearance_mm == pytest.approx(0.381)

    with pytest.raises(ValueError, match="Unknown fabricator"):
        get_fabricator_profile("unknown_fab")


def test_scaffold_with_fab_and_agent_template_requirement(tmp_path: Path) -> None:
    project_root, agent_file = scaffold_project(tmp_path / "fab_proj", agent="antigravity", fab="pcbway")
    constraints = json.loads((project_root / "constraints.json").read_text(encoding="utf-8"))
    assert constraints["fabricator_profile"] == "pcbway"

    agent_text = agent_file.read_text(encoding="utf-8")
    assert "fabricator_profile" in agent_text
    assert "jlcpcb" in agent_text
    assert "pcbway" in agent_text
    assert "oshpark" in agent_text


def test_cli_init_with_fab_option(tmp_path: Path) -> None:
    runner = CliRunner()
    target = tmp_path / "cli_fab_proj"
    res = runner.invoke(app, ["--init", str(target), "--agent", "claude", "--fab", "oshpark"])
    assert res.exit_code == 0, res.output
    assert "Fabricator profile: oshpark" in res.output

    constraints = json.loads((target / "constraints.json").read_text(encoding="utf-8"))
    assert constraints["fabricator_profile"] == "oshpark"


def test_find_fixed_constraint_conflicts_enforces_fabricator_limits() -> None:
    snapshot = BoardGeometrySnapshot(
        extracted_at="2026-12-04T00:00:00Z",
        components_count=1,
        pads_count=1,
        nets_count=1,
        board_outline={"width_mm": 40.0, "height_mm": 30.0},
        components={
            "R1": ComponentGeometry(
                designator="R1",
                primitive_id="R1",
                footprint="Resistor_SMD:R_0603_1608Metric",
                x_mm=10.0,
                y_mm=10.0,
                rotation=0.0,
                layer=1,
                locked=False,
                courtyard_w_mm=2.0,
                courtyard_h_mm=1.0,
            )
        },
        nets={"GND": [("R1", "1")]},
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "fab_check",
            "fabricator_profile": "oshpark",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 2,
                "edge_clearance_mm": 0.20,
            },
            "net_classes": {
                "fine": {"track_width_mm": 0.12, "clearance_mm": 0.12},
            },
        }
    )

    conflicts = find_fixed_constraint_conflicts(snapshot, constraints)
    assert any("edge_clearance_mm" in c and "OSHPark" in c for c in conflicts)
    assert any("track_width_mm=0.12" in c and "OSHPark" in c for c in conflicts)
    assert any("clearance_mm=0.12" in c and "OSHPark" in c for c in conflicts)

    valid = apply_fabricator_profile(
        BoardConstraints.model_validate(
            {"project": "fab_ok", "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2}}
        ),
        "jlcpcb",
    )
    assert valid.fabricator_profile == "jlcpcb"
    assert find_fixed_constraint_conflicts(snapshot, valid) == []


def test_sync_kicad_pro_design_rules(tmp_path: Path) -> None:
    """`sync_kicad_pro_design_rules` updates `board.design_settings.rules` for the active fab."""
    from prompt2gerber.kicad.pcb_adapter import sync_kicad_pro_design_rules

    pro_path = tmp_path / "Demo.kicad_pro"
    pro_path.write_text(
        json.dumps({"board": {"design_settings": {"rules": {"min_track_width": 0.2}}}}),
        encoding="utf-8",
    )
    constraints = BoardConstraints.model_validate(
        {
            "project": "Demo",
            "fabricator_profile": "jlcpcb",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 2, "edge_clearance_mm": 0.5},
        }
    )

    assert sync_kicad_pro_design_rules(pro_path, constraints) is True
    updated = json.loads(pro_path.read_text(encoding="utf-8"))
    rules = updated["board"]["design_settings"]["rules"]
    assert rules["min_track_width"] == pytest.approx(0.127)
    assert rules["min_clearance"] == pytest.approx(0.127)
    assert rules["min_via_diameter"] == pytest.approx(0.45)
    assert rules["min_via_annular_width"] == pytest.approx(0.075)
    assert rules["min_through_hole_diameter"] == pytest.approx(0.3)
    assert rules["min_hole_clearance"] == pytest.approx(0.2)
    assert rules["min_copper_edge_clearance"] == pytest.approx(0.2)
    dru_path = tmp_path / "Demo.kicad_dru"
    assert dru_path.is_file()
    dru_text = dru_path.read_text(encoding="utf-8")
    assert "# BEGIN prompt2gerber_edge_clearance" in dru_text
    assert "(constraint edge_clearance (min 0.500mm))" in dru_text
    assert "# END prompt2gerber_edge_clearance" in dru_text


def test_resolve_layer_heights_mm() -> None:
    """`resolve_layer_heights_mm` returns stackup heights for 4+ layer boards and `None` for 2L."""
    from prompt2gerber.fabricators import resolve_layer_heights_mm

    c2 = BoardConstraints.model_validate(
        {"project": "L2", "board": {"width_mm": 30.0, "height_mm": 20.0, "layers": 2}}
    )
    assert resolve_layer_heights_mm(c2) is None

    c4 = BoardConstraints.model_validate(
        {
            "project": "L4",
            "fabricator_profile": "jlcpcb",
            "board": {"width_mm": 30.0, "height_mm": 20.0, "layers": 4},
        }
    )
    assert resolve_layer_heights_mm(c4) == [0.0, 0.21, 1.39, 1.6]

    c6 = BoardConstraints.model_validate(
        {
            "project": "L6",
            "board": {
                "width_mm": 30.0,
                "height_mm": 20.0,
                "layers": 6,
                "stackup": {"layer_heights_mm": [0.0, 0.1, 0.5, 1.1, 1.5, 1.6]},
            },
        }
    )
    assert resolve_layer_heights_mm(c6) == [0.0, 0.1, 0.5, 1.1, 1.5, 1.6]
