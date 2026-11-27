# prompt2gerber

`prompt2gerber` is a Python CLI tool and project scaffolder (distributed via `uv tool`) that turns natural-language hardware prompts into fabrication-ready PCB **Gerber** and **Excellon** drill files for multi-layer boards (including microcontrollers, full schematics, and autorouting).

## Installation & Usage (Planned)

```bash
# Install globally as an isolated CLI tool
uv tool install prompt2gerber

# Or in editable mode during development
uv tool install --editable .

# Scaffold a new standalone PCB project tailored for an AI agent
prompt2gerber --init NewPCB --agent antigravity
```

## Architecture Overview

`prompt2gerber` separates the reusable CLI toolchain from the generated PCB workspaces:

1. **Project Scaffolder (`--init <Project> --agent <Agent>`):**
   Creates a clean, standalone KiCad-compatible PCB workspace (`libs/`, `docs/`, `routing/`, `fab/`, `.gitignore`, JSON contracts) along with agent-specific adapter files (e.g., `AGENTS.md` for Antigravity, `CLAUDE.md` for Claude, `.cursor/rules/` for Cursor).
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
│   ├── cli.py                   # Typer CLI entry point (--init, pipeline commands)
│   ├── schemas/                 # Pydantic models & JSON schemas (netlist, constraints, manifest)
│   ├── engines/                 # Pure algorithmic engines ported from OBD2 (placer, emc, dsn, stitcher, dfm)
│   ├── kicad/                   # Isolated KiCad CLI / file adapter (replaces EasyEDA bridge)
│   └── templates/               # Packaged PCB workspace & agent templates (--init --agent)
├── data/components/             # Human-reviewed JSON database of complex components
└── tests/                       # Unit and integration tests
```

## Project Status

Planning / Early setup. See [ROADMAP.md](ROADMAP.md) for the step-by-step implementation plan.
