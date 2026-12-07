# prompt2gerber

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/Packaging-uv%20tool-DE5FE9?style=for-the-badge&logo=astral&logoColor=white)](https://docs.astral.sh/uv/)
[![EDA: KiCad Headless](https://img.shields.io/badge/EDA-KiCad%20Headless-314CB0?style=for-the-badge&logo=kicad&logoColor=white)](https://www.kicad.org/)
[![Router: Freerouting](https://img.shields.io/badge/Router-Freerouting%20CLI-0E7C7B?style=for-the-badge)](https://freerouting.org/)
[![Validation: Pydantic](https://img.shields.io/badge/Schema-Pydantic-E92063?style=for-the-badge&logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![AI Agents](https://img.shields.io/badge/Workflow-AI%20Agents-10A37F?style=for-the-badge)](./AGENTS.md)
[![Status: Alpha](https://img.shields.io/badge/Status-Alpha-10B981?style=for-the-badge)](./CHANGELOG.md)
[![License](https://img.shields.io/badge/License-Apache%202.0%20%2F%20CERN--OHL--P%20v2-blue?style=for-the-badge)](./LICENSE)

`prompt2gerber` is a Python CLI tool and project scaffolder (distributed via `uv tool`) that turns natural-language hardware prompts into fabrication-ready PCB **Gerber** and **Excellon** drill files for multi-layer boards (including microcontrollers, full schematics, and autorouting).

## Installation & Usage (Planned)

```bash
# Install globally as an isolated CLI tool
uv tool install prompt2gerber

# Or in editable mode during development
uv tool install --editable .

# Verify local environment (kicad-cli, KiCad libraries, Freerouting/JRE)
prompt2gerber doctor

# Scaffold a new standalone PCB project tailored for an AI agent
prompt2gerber --init NewPCB --agent antigravity
```

## Platform Support & Prerequisites

* **Target Platforms:** **Windows, macOS, and Linux** — currently **only Windows is operational and verified**; macOS and Linux support (KiCad discovery, portable JRE/router paths, and CI validation) is planned.
* **KiCad (`kicad-cli` + standard libraries):** Not bundled inside the Python wheel; install locally (on Windows: `winget install KiCad.KiCad`).
* **Freerouting & JRE:** Managed automatically by `prompt2gerber` (cached portable runtime).
* Run `prompt2gerber doctor` to validate that all external tools are detected.

## Architecture Overview

`prompt2gerber` separates the reusable CLI toolchain from the generated PCB workspaces:

1. **Project Scaffolder (`--init <Project> --agent <Agent>` & `--update <Project>`):**
   Creates a clean, standalone KiCad-compatible PCB workspace (`libs/`, `docs/`, `routing/`, `fab/`, `.gitignore`, JSON contracts, `docs/review/guidelines.md`) along with agent-specific adapter files (e.g., `AGENTS.md` for Antigravity, `CLAUDE.md` for Claude, `.cursor/rules/` for Cursor), the `datasheet-extract` and `review` skills (`review_tool.py`), and local MCP config (`.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json`) when supported. Run `prompt2gerber --update <Project>` later to refresh agent instructions, skills, and local MCP config without touching `netlist.json`, `constraints.json`, `manifest.json`, or KiCad files.
2. **Two Decoupled CLI Pipelines:**

```text
User Prompt
   │
   ▼
[ LLM ] ──► netlist.json (BOM, semantics, power rails, functional blocks, explicit pin-to-pin nets)
               │
               ▼
   Pipeline 1: netlist.json ──► KiCad Schematic (.kicad_sch) + ERC
               │                 (skidl / ato validation + analog sizing helpers like buck-compensation)
               ▼
   Pipeline 2: Schematic + constraints.json / manifest.json
               ──► KiCad PCB (.kicad_pcb)
               ──► EMC Simulated Annealing Placer + Freerouting CLI + DSN Metrology + Stitching
               ──► Gerber / Excellon + DRC + SVG/PNG
```

### Key Design Principles

* **Strict LLM Boundary:** The LLM only generates `netlist.json` (components, semantics, and explicit pin-to-pin nets). All schematic generation, placement, routing, and Gerber export are deterministic.
* **Proven JSON Contracts (Evolved from `OBD2`):**
  * `netlist.json` builds on `bom.schema.json` + `semantics.schema.json` (designators, MPN/LCSC, `power_rails`, `functional_blocks`) and adds explicit `nets` connectivity.
  * Pipeline 2 consumes `constraints.json` (`board`, `anchors`, `keepout_zones`, `net_classes`, `plane_nets`) and `manifest.json` (`packages`, `placement_constraints`, `rigid_groups`, `cem_target`), directly compatible with the placement/EMC/routing engines ported from `../OBD2`.
* **Reusable Algorithmic Engines + KiCad CLI Adapter:**
  * Core engines ported from `../OBD2` (`pcb-placer` simulated annealing & `emc_physics`, `freerouting` JRE/DSN patcher/CLI runner, `pcb-synthesizer` closed-loop & `dsn_metrics`, `pcb-stitcher`, `pcb-dfm`, `buck-compensation`, `ratio-solver`) remain pure, EDA-agnostic Python modules.
  * All KiCad interactions (`kicad-cli`, schematic/PCB generation, DSN/SES exchange, ERC/DRC, Gerber export) are isolated in a dedicated `kicad/` adapter module — replacing the legacy EasyEDA bridge.
* **Component Library Strategy:**
  * Standard KiCad libraries for common/simple parts.
  * Complex parts (e.g., MCUs, specialized ICs) stored in a local JSON database (`data/components/`) extracted from manufacturer datasheets with LLM assistance and **human-reviewed** before use.
* **100% CLI Workflow:** Driven via Python CLI (`typer`/`click`, Pydantic, agnostic LLM SDK) installed via `uv tool`, keeping target PCB workspaces free of Python virtual environments.

## Repository Layout

```text
prompt2gerber/
├── pyproject.toml
├── AGENTS.md
├── README.md
├── ROADMAP.md
├── src/prompt2gerber/
│   ├── cli/                     # Typer CLI entry point (--init, pipeline, mcp commands)
│   ├── mcp_server.py            # Local JSON-RPC 2.0 stdio MCP server (`prompt2gerber mcp`)
│   ├── schemas/                 # Pydantic models & JSON schemas (netlist, constraints, manifest)
│   ├── engines/                 # Pure algorithmic engines ported from OBD2 (placer, emc, dsn, stitcher, dfm)
│   ├── kicad/                   # Isolated KiCad CLI / file adapter (replaces EasyEDA bridge)
│   └── templates/               # Packaged PCB workspace & agent templates (--init --agent)
├── data/components/             # Human-reviewed JSON database of complex components
└── tests/                       # Unit and integration tests
```

## MCP Server Integration

`prompt2gerber` ships a zero-dependency JSON-RPC 2.0 stdio MCP server (`prompt2gerber mcp`) exposing `search`, `pins`, `sch_build`, `pcb_build`, and `build`:

* **Project-local agents (`claude`, `cursor`, `copilot`):** `--init` automatically creates `.mcp.json`, `.cursor/mcp.json`, or `.vscode/mcp.json`.
* **Global-config agents (`antigravity`, `windsurf`, etc.):** Register the server once with:

```bash
prompt2gerber mcp install --agent antigravity
```

## Prompt Examples

See [docs/prompt-examples.md](docs/prompt-examples.md) for concise, intent-first prompt examples that produce clean `netlist.json` and `constraints.json` contracts.

## Project Status

Active Alpha release (all core Steps 1–6 completed). See [CHANGELOG.md](CHANGELOG.md) for release notes and [ROADMAP.md](ROADMAP.md) for the architecture milestones.

## License

Dual-licensed under **Apache License 2.0** (software and tooling) and **CERN-OHL-P v2** (hardware designs). See [LICENSE](LICENSE) for full details.
