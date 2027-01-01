"""Project scaffolder for `prompt2gerber --init <Project> --agent <Agent>`."""

from __future__ import annotations

import importlib.resources
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from prompt2gerber.fabricators import apply_fabricator_profile, get_fabricator_profile
from prompt2gerber.migration_audit import write_workspace_tool_version
from prompt2gerber.schemas import BoardConstraints, Netlist, PcbManifest


@dataclass(frozen=True)
class AgentAdapter:
    """Target file path and optional prefix/frontmatter for an AI coding agent."""

    name: str
    relative_path: str
    skills_dir: str = ".agents/skills"
    frontmatter: str = ""
    mcp_config_path: str | None = None
    mcp_config_key: str = "mcpServers"


AGENT_ADAPTERS: dict[str, AgentAdapter] = {
    "antigravity": AgentAdapter(name="antigravity", relative_path="AGENTS.md"),
    "claude": AgentAdapter(
        name="claude",
        relative_path="CLAUDE.md",
        skills_dir=".claude/skills",
        mcp_config_path=".mcp.json",
    ),
    "copilot": AgentAdapter(
        name="copilot",
        relative_path=".github/copilot-instructions.md",
        mcp_config_path=".github/mcp.json",
        mcp_config_key="mcpServers",
    ),
    "mistral": AgentAdapter(name="mistral", relative_path="AGENTS.md"),
    "codex": AgentAdapter(name="codex", relative_path="AGENTS.md"),
    "cursor": AgentAdapter(
        name="cursor",
        relative_path=".cursor/rules/prompt2gerber.mdc",
        frontmatter="---\ndescription: prompt2gerber PCB workspace rules\nalwaysApply: true\n---\n\n",
        mcp_config_path=".cursor/mcp.json",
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


def _write_agent_tooling(project_root: Path, project_name: str, adapter: AgentAdapter) -> Path:
    """Write or refresh agent instructions, skills, local MCP config, and missing guidelines."""
    skill_rel_path = f"{adapter.skills_dir}/datasheet-extract/SKILL.md"
    review_skill_dir = f"{adapter.skills_dir}/review"
    review_skill_rel_path = f"{review_skill_dir}/SKILL.md"
    pcb_3d_review_skill_dir = f"{adapter.skills_dir}/pcb-3d-review"
    pcb_3d_review_skill_rel_path = f"{pcb_3d_review_skill_dir}/SKILL.md"

    agent_file = project_root / adapter.relative_path
    agent_file.parent.mkdir(parents=True, exist_ok=True)
    rendered = _load_template("agent_instructions.md.tmpl").format(
        project_name=project_name,
        agent_name=adapter.name,
        skill_rel_path=skill_rel_path,
        review_skill_rel_path=review_skill_rel_path,
        pcb_3d_review_skill_rel_path=pcb_3d_review_skill_rel_path,
    )
    agent_file.write_text(f"{adapter.frontmatter}{rendered}", encoding="utf-8")

    skill_file = project_root / skill_rel_path
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    skill_file.write_text(
        _load_template("datasheet_extract_skill.md.tmpl").format(project_name=project_name),
        encoding="utf-8",
    )

    pcb_3d_skill_file = project_root / pcb_3d_review_skill_rel_path
    pcb_3d_skill_file.parent.mkdir(parents=True, exist_ok=True)
    pcb_3d_skill_file.write_text(
        _load_template("pcb_3d_review_skill.md.tmpl").format(project_name=project_name),
        encoding="utf-8",
    )

    review_root = project_root / review_skill_dir
    (review_root / "scripts").mkdir(parents=True, exist_ok=True)
    (review_root / "templates").mkdir(parents=True, exist_ok=True)
    (review_root / "SKILL.md").write_text(
        _load_template("review_skill.md.tmpl").format(
            project_name=project_name,
            skill_dir=review_skill_dir,
        ),
        encoding="utf-8",
    )
    (review_root / "scripts" / "review_tool.py").write_text(
        _load_template("review_tool.py.tmpl"),
        encoding="utf-8",
    )
    guidelines_tmpl = _load_template("review_guidelines_base.md.tmpl")
    (review_root / "templates" / "guidelines_base.md").write_text(
        guidelines_tmpl,
        encoding="utf-8",
    )
    docs_review_dir = project_root / "docs" / "review"
    docs_review_dir.mkdir(parents=True, exist_ok=True)
    guidelines_file = docs_review_dir / "guidelines.md"
    if not guidelines_file.exists():
        guidelines_file.write_text(
            guidelines_tmpl.replace("[Project Name]", project_name),
            encoding="utf-8",
        )

    if adapter.mcp_config_path is not None:
        write_mcp_server_entry(
            project_root / adapter.mcp_config_path,
            root_key=adapter.mcp_config_key,
            command="prompt2gerber",
            workspace_root=project_root,
        )

    return agent_file


def detect_agent(project_root: Path) -> str:
    """Infer the configured agent adapter in an existing workspace (defaults to `antigravity`)."""
    checks = [
        (".cursor/rules/prompt2gerber.mdc", "cursor"),
        ("CLAUDE.md", "claude"),
        (".github/copilot-instructions.md", "copilot"),
        (".windsurfrules", "windsurf"),
    ]
    for rel, name in checks:
        if (project_root / rel).is_file():
            return name
    return "antigravity"


def scaffold_project(
    target_dir: Path,
    agent: str = "antigravity",
    allow_non_empty: bool = False,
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
    if project_root.exists() and any(project_root.iterdir()) and not allow_non_empty:
        raise FileExistsError(
            f"Target directory '{project_root}' already exists and is not empty. "
            "Use --update to refresh agent tooling in an existing workspace."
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

    agent_file = _write_agent_tooling(project_root, project_name, AGENT_ADAPTERS[agent_key])
    write_workspace_tool_version(project_root)
    return project_root, agent_file


def update_project(
    target_dir: Path,
    agent: str | None = None,
) -> tuple[Path, str, Path]:
    """Update agent instructions, skills, and local MCP config without touching design files.

    Returns `(project_root, resolved_agent_key, agent_file_path)`.
    """
    project_root = Path(target_dir).resolve()
    if not project_root.is_dir():
        raise FileNotFoundError(
            f"Target workspace '{project_root}' does not exist. Use --init to create it."
        )

    agent_key = (agent if agent is not None else detect_agent(project_root)).lower().strip()
    if agent_key not in AGENT_ADAPTERS:
        supported = ", ".join(sorted(AGENT_ADAPTERS))
        raise ValueError(f"Unsupported agent '{agent_key}'. Supported agents: {supported}")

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

    gitignore_file = project_root / ".gitignore"
    if not gitignore_file.exists():
        gitignore_file.write_text(_PCB_GITIGNORE, encoding="utf-8")

    agent_file = _write_agent_tooling(project_root, project_root.name, AGENT_ADAPTERS[agent_key])
    write_workspace_tool_version(project_root)
    return project_root, agent_key, agent_file


def write_mcp_server_entry(
    config_path: Path,
    root_key: str = "mcpServers",
    command: str | None = None,
    workspace_root: Path | None = None,
) -> Path:
    """Register or update the `prompt2gerber` stdio entry in an MCP JSON config file."""
    resolved_cmd = command or shutil.which("prompt2gerber") or "prompt2gerber"
    data: dict[str, object] = {}
    if config_path.is_file():
        loaded = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    servers = data.get(root_key)
    if not isinstance(servers, dict):
        servers = {}
        data[root_key] = servers
    entry: dict[str, object] = {"command": resolved_cmd, "args": ["mcp"]}
    if workspace_root is not None:
        entry["env"] = {"PROMPT2GERBER_MCP_ROOT": str(Path(workspace_root).resolve())}
    servers["prompt2gerber"] = entry
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return config_path


def install_global_mcp_config(
    agent: str = "antigravity",
    home_dir: Path | None = None,
) -> list[Path]:
    """Install the `prompt2gerber` MCP entry into global user config(s) for `agent`."""
    home = Path(home_dir).resolve() if home_dir is not None else Path.home()
    key = agent.lower().strip()
    targets: dict[str, list[tuple[Path, str]]] = {
        "antigravity": [
            (home / ".gemini" / "antigravity" / "mcp_config.json", "mcpServers"),
        ],
        "windsurf": [(home / ".codeium" / "windsurf" / "mcp_config.json", "mcpServers")],
        "claude": [(home / ".claude.json", "mcpServers")],
        "cursor": [(home / ".cursor" / "mcp.json", "mcpServers")],
    }
    agy_cli_dir = home / ".gemini" / "antigravity-cli"
    if agy_cli_dir.is_dir():
        targets["antigravity"].append((agy_cli_dir / "mcp-config.json", "mcpServers"))

    if key == "all":
        selected = [item for entries in targets.values() for item in entries]
    elif key in targets:
        selected = targets[key]
    else:
        supported = ", ".join(sorted([*targets.keys(), "all"]))
        raise ValueError(f"Unsupported MCP target agent '{agent}'. Supported: {supported}")

    return [write_mcp_server_entry(path, root_key=root_key) for path, root_key in selected]
