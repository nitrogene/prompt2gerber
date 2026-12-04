"""Project scaffolder for `prompt2gerber --init <Project> --agent <Agent>`."""

from __future__ import annotations

import importlib.resources
import json
from dataclasses import dataclass
from pathlib import Path

from prompt2gerber.fabricators import apply_fabricator_profile, get_fabricator_profile
from prompt2gerber.schemas import BoardConstraints, Netlist, PcbManifest


@dataclass(frozen=True)
class AgentAdapter:
    """Target file path and optional prefix/frontmatter for an AI coding agent."""

    name: str
    relative_path: str
    skills_dir: str = ".agents/skills"
    frontmatter: str = ""


AGENT_ADAPTERS: dict[str, AgentAdapter] = {
    "antigravity": AgentAdapter(name="antigravity", relative_path="AGENTS.md"),
    "claude": AgentAdapter(
        name="claude",
        relative_path="CLAUDE.md",
        skills_dir=".claude/skills",
    ),
    "copilot": AgentAdapter(name="copilot", relative_path=".github/copilot-instructions.md"),
    "mistral": AgentAdapter(name="mistral", relative_path="AGENTS.md"),
    "codex": AgentAdapter(name="codex", relative_path="AGENTS.md"),
    "cursor": AgentAdapter(
        name="cursor",
        relative_path=".cursor/rules/prompt2gerber.mdc",
        frontmatter="---\ndescription: prompt2gerber PCB workspace rules\nalwaysApply: true\n---\n\n",
    ),
    "windsurf": AgentAdapter(name="windsurf", relative_path=".windsurfrules"),
}

_PCB_GITIGNORE = """# KiCad backups & locks
*-backups/
*.lck
*.bak
*.kicad_pcb-bak
*.kicad_sch-bak
fp-info-cache

# SKiDL / routing / fabrication outputs
*.erc
*.log
*_sklib.py
routing/*.dsn
routing/*.ses
fab/
"""


def _load_template(filename: str) -> str:
    template_ref = importlib.resources.files("prompt2gerber.templates").joinpath(filename)
    return template_ref.read_text(encoding="utf-8")


def _starter_netlist(project_name: str) -> dict[str, object]:
    model = Netlist.model_validate(
        {
            "project": project_name,
            "version": "0.1.0",
            "description": f"Starter netlist for {project_name}. Replace with prompt-generated circuit.",
            "power_rails": {
                "VCC_3V3": {"nominal_v": 3.3, "type": "input"},
            },
            "functional_blocks": {
                "indicator": {
                    "title": "Status LED",
                    "description": "Minimal starter indicator circuit",
                    "components": ["R1", "D1"],
                }
            },
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "1k",
                    "package": "0603",
                    "block": "indicator",
                    "role": "current_limiting",
                },
                "D1": {
                    "symbol": "Device:LED",
                    "footprint": "LED_SMD:LED_0603_1608Metric",
                    "value": "GREEN",
                    "package": "0603",
                    "block": "indicator",
                    "role": "status_led",
                },
            },
            "nets": [
                {"name": "VCC_3V3", "connections": [{"ref": "R1", "pin": "1"}]},
                {
                    "name": "LED_ANODE",
                    "connections": [{"ref": "R1", "pin": "2"}, {"ref": "D1", "pin": "2"}],
                },
                {"name": "GND", "connections": [{"ref": "D1", "pin": "1"}]},
            ],
            "board_hints": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 2,
                "mounting_holes": [{"diameter_mm": 2.2, "placement": "corners"}],
            },
        }
    )
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


def _starter_constraints(project_name: str, fab: str | None = None) -> dict[str, object]:
    model = BoardConstraints.model_validate(
        {
            "project": project_name,
            "version": "0.1.0",
            "board": {
                "width_mm": 40.0,
                "height_mm": 30.0,
                "layers": 2,
                "edge_clearance_mm": 0.5,
            },
            "anchors": {},
            "plane_nets": ["GND"],
            "net_classes": {
                "GND": {"nets": ["GND"], "track_width_mm": 0.3, "clearance_mm": 0.2},
                "default": {"track_width_mm": 0.25, "clearance_mm": 0.2},
            },
        }
    )
    if fab is not None:
        model = apply_fabricator_profile(model, fab)
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


def _starter_manifest(project_name: str) -> dict[str, object]:
    model = PcbManifest.model_validate(
        {
            "project": project_name,
            "version": "0.1.0",
            "power_nets": ["VCC_3V3", "GND"],
            "packages": {},
            "components": {},
        }
    )
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


def _starter_kicad_pro(project_name: str) -> dict[str, object]:
    return {
        "meta": {"filename": f"{project_name}.kicad_pro", "version": 1},
        "board": {"3dviewports": [], "design_settings": {}},
        "sheets": [],
    }


def scaffold_project(
    target_dir: Path,
    agent: str = "antigravity",
    force: bool = False,
    fab: str | None = None,
) -> tuple[Path, Path]:
    """Scaffold a standalone PCB workspace and agent adapter at `target_dir`.

    Returns `(project_root, agent_file_path)`.
    """
    agent_key = agent.lower().strip()
    if agent_key not in AGENT_ADAPTERS:
        supported = ", ".join(sorted(AGENT_ADAPTERS))
        raise ValueError(f"Unsupported agent '{agent}'. Supported agents: {supported}")
    if fab is not None:
        get_fabricator_profile(fab)

    project_root = Path(target_dir).resolve()
    if project_root.exists() and any(project_root.iterdir()) and not force:
        raise FileExistsError(
            f"Target directory '{project_root}' already exists and is not empty. "
            "Use --force to overwrite."
        )

    project_name = project_root.name
    for subdir in (
        "libs/symbols",
        "libs/footprints",
        "libs/components",
        "docs",
        "routing",
        "fab/gerbers",
        "fab/reports",
    ):
        (project_root / subdir).mkdir(parents=True, exist_ok=True)

    (project_root / ".gitignore").write_text(_PCB_GITIGNORE, encoding="utf-8")
    (project_root / f"{project_name}.kicad_pro").write_text(
        json.dumps(_starter_kicad_pro(project_name), indent=2) + "\n",
        encoding="utf-8",
    )
    (project_root / "netlist.json").write_text(
        json.dumps(_starter_netlist(project_name), indent=2) + "\n",
        encoding="utf-8",
    )
    (project_root / "constraints.json").write_text(
        json.dumps(_starter_constraints(project_name, fab=fab), indent=2) + "\n",
        encoding="utf-8",
    )
    (project_root / "manifest.json").write_text(
        json.dumps(_starter_manifest(project_name), indent=2) + "\n",
        encoding="utf-8",
    )

    adapter = AGENT_ADAPTERS[agent_key]
    skill_rel_path = f"{adapter.skills_dir}/datasheet-extract/SKILL.md"

    agent_file = project_root / adapter.relative_path
    agent_file.parent.mkdir(parents=True, exist_ok=True)
    rendered = _load_template("agent_instructions.md.tmpl").format(
        project_name=project_name,
        agent_name=adapter.name,
        skill_rel_path=skill_rel_path,
    )
    agent_file.write_text(f"{adapter.frontmatter}{rendered}", encoding="utf-8")

    skill_file = project_root / skill_rel_path
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    skill_file.write_text(
        _load_template("datasheet_extract_skill.md.tmpl").format(project_name=project_name),
        encoding="utf-8",
    )

    return project_root, agent_file
