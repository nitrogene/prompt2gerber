# prompt2gerber

[![CI](https://github.com/nitrogene/prompt2gerber/actions/workflows/ci.yml/badge.svg)](https://github.com/nitrogene/prompt2gerber/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/nitrogene/prompt2gerber/graph/badge.svg)](https://codecov.io/gh/nitrogene/prompt2gerber)

[![Python](https://img.shields.io/badge/Python-3.13+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/Packaging-uv%20tool-DE5FE9?style=for-the-badge&logo=astral&logoColor=white)](https://docs.astral.sh/uv/)
[![EDA: KiCad Headless](https://img.shields.io/badge/EDA-KiCad%20Headless-314CB0?style=for-the-badge&logo=kicad&logoColor=white)](https://www.kicad.org/)
[![Router: FastRoute](https://img.shields.io/badge/Router-FastRoute%20CLI-0E7C7B?style=for-the-badge)](https://github.com/parisxmas/fastroute)
[![Validation: Pydantic](https://img.shields.io/badge/Schema-Pydantic-E92063?style=for-the-badge&logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![AI Agents](https://img.shields.io/badge/Workflow-AI%20Agents-10A37F?style=for-the-badge)](./AGENTS.md)
[![Status: Alpha](https://img.shields.io/badge/Status-Alpha-10B981?style=for-the-badge)](./CHANGELOG.md)
[![License](https://img.shields.io/badge/License-Apache%202.0%20%2F%20CERN--OHL--P%20v2-blue?style=for-the-badge)](./LICENSE)

`prompt2gerber` is a Python CLI tool and project scaffolder (distributed via `uv tool`) that turns natural-language hardware prompts into fabrication-ready PCB **Gerber** and **Excellon** drill files for multi-layer boards (including microcontrollers, full schematics, and autorouting).

## Installation & Usage

```bash
# Install globally as an isolated CLI tool
uv tool install prompt2gerber

# Or in editable mode during development
uv tool install --editable .

# Verify local environment (kicad-cli, KiCad libraries, FastRoute)
prompt2gerber doctor

# Scaffold a new standalone PCB project tailored for an AI agent
prompt2gerber --init NewPCB --agent antigravity
```

## Platform Support & Prerequisites

* **Target Platforms:** **Windows, macOS, and Linux** (tested in multi-OS CI).
* **KiCad (`kicad-cli` + standard libraries):** Not bundled inside the Python wheel; install locally (Windows: `winget install KiCad.KiCad`, macOS: `brew install --cask kicad`, Linux: package manager).
* **FastRoute (Rust autorouter):** Managed automatically by `prompt2gerber` (cached portable native binary).
* Run `prompt2gerber doctor` to validate that all external tools are detected.

## Key Capabilities

* **Multi-Agent Workspace Scaffolder (`--init`, `--update`):** Generates standalone KiCad PCB workspaces with agent adapters (`antigravity`, `claude`, `copilot`, `mistral`, `codex`, `cursor`, `windsurf`), `datasheet-extract`, `review`, and `pcb-3d-review` skills, and local MCP configs. `--update` refreshes agent tooling without touching design contracts.
* **Component Discovery & Family-Organized DB:** Fast single-file `catalog.json` index (`search`, MCP `kicad_search`) and searchable [GitHub Pages catalog](https://nitrogene.github.io/prompt2gerber/) covering **103 extracted components** (`hardware_verified` / `human_verified` / `cross_verified` / `ai_extracted` tiers) across 10 family folders under `data/components/<family>/` plus `To Do` candidates from a 500-part DIY catalog (`data/components/README.md`), O(N) pinout extraction (`pins`, including workspace `libs/symbols/`), and `components sync/datasheet/validate/approve`.
* **Pipeline 1 — Schematic & ERC (`sch build`, `sch generate`):** Component-group rules (`group_rules.py`), TPS54331 buck compensation sizing (`analog buck`), hierarchical block-per-page `.kicad_sch` layout (`SKiDL`), `kicad-cli sch erc`, and an LLM self-repair loop (`<= 3` retries) syncing `board_hints` to `constraints.json`.
* **Pipeline 2 — Placement, Routing & Fabrication (`pcb build`, `build`, `generate`):**
  * Fabricator profiles (`--fab jlcpcb|jlcpcb-hdi|pcbway|oshpark`) enforcing manufacturer track/clearance/via/edge rules, plus automatic NPTH mounting-hole drilling from `board.mounting_holes`.
  * Collision-free simulated annealing placer (`annealer.py`, `emc_physics.py`) supporting double-sided placement and custom `outline_polygon_mm` board shapes.
  * Native `FastRoute` autorouting with differential pairs (`.pairs`), length matching (`.tune`), incremental `--initial-session` seeding, adaptive `--max-time`, and per-stage `stage_timings_sec` profiling.
  * Interactive macro PCB layout UI (`pcb ui`) to visually adjust board dimensions, mounting holes, and edge-connector orientation before routing, plus multi-part VRML 2.0 fallback 3D models (`OBD-II/J1962`, `3.5 mm Jack`, `USB-C`, `RJ45`, switches, inductors, connectors, ICs) when footprints lack `.step`/`.wrl` files.
  * Optional parametric 3D enclosure generation (`enclosure build`, `pcb build --enclosure`) producing manufacturer-ready `enclosure_bottom.stl` / `enclosure_top.stl`, editable `enclosure.scad`, and `pcb_preview.glb` under `fab/enclosure/`, plus an interactive Three.js fit viewer (`enclosure ui`) with **Compact ↔ Exploded** toggle, shell opacity slider, and automatic shutdown on tab close.
  * SES metrology, GND stitching vias, `kicad-cli pcb drc`, Gerber RS-274X + Excellon drills, Pick-and-Place CPL, BOM CSV, 3D STEP, SVG previews, multi-angle 3D PNG renders (`pcb render`), local region/DRC inspection (`pcb inspect`), `fab/reports/build_report.md` (always written even on DRC fail), and hardware `docs/bringup.md` checklist.
* **Curated PCB Knowledge Base (`prompt2gerber kb`, `data/knowledge/`):** Packaged, source-traceable PCB design rules (`rules`, `stackup`, `bga-fanout`, `power`, `si-emc`, `dfm-assembly`, `interfaces-esd`, `calibration`) and machine-readable `design-rules.json` wired into EDA engines, `kb list/show/search`, and MCP.
* **Local MCP Server (`prompt2gerber mcp`, `mcp install`):** Zero-dependency JSON-RPC 2.0 stdio server exposing `search`, `pins`, `sch_build`, `pcb_build`, `build`, `pcb_inspect`, `kb_search`, and `kb_show`.

## Architecture Overview

`prompt2gerber` separates the reusable CLI toolchain from the generated PCB workspaces:

1. **Project Scaffolder (`--init <Project> --agent <Agent>` & `--update <Project>`):**
   Creates a clean, standalone KiCad-compatible PCB workspace (`libs/`, `docs/`, `routing/`, `fab/`, `.gitignore`, JSON contracts, `docs/review/guidelines.md`) along with agent-specific adapter files (e.g., `AGENTS.md` for Antigravity, `CLAUDE.md` for Claude, `.cursor/rules/` for Cursor), the `datasheet-extract` and `review` skills (`review_tool.py`), and local MCP config (`.mcp.json`, `.cursor/mcp.json`, `.github/mcp.json`) when supported. Run `prompt2gerber --update <Project>` later to refresh agent instructions, skills, and local MCP config without touching `netlist.json`, `constraints.json`, `manifest.json`, or KiCad files.
2. **Two Decoupled CLI Pipelines:**

```text
User Prompt
   │
   ▼
[ LLM ] ──► netlist.json (BOM, semantics, power rails, functional blocks, explicit pin-to-pin nets)
               │
               ▼
   Pipeline 1: netlist.json ──► KiCad Schematic (.kicad_sch) + ERC
               │                 (SKiDL + component-group validation + analog sizing helpers like buck-compensation)
               ▼
   Pipeline 2: Schematic + constraints.json / manifest.json
               ──► KiCad PCB (.kicad_pcb)
               ──► EMC Simulated Annealing Placer + FastRoute CLI + DSN Metrology + Stitching
               ──► Gerber / Excellon + DRC + SVG
```

### Key Design Principles

* **Strict LLM Boundary:** The LLM only generates `netlist.json` (components, semantics, and explicit pin-to-pin nets). All schematic generation, placement, routing, and Gerber export are deterministic.
* **Proven JSON Contracts (Evolved from `OBD2`):**
  * `netlist.json` builds on `bom.schema.json` + `semantics.schema.json` (designators, MPN/LCSC, `power_rails`, `functional_blocks`) and adds explicit `nets` connectivity.
  * Pipeline 2 consumes `constraints.json` (`board`, `anchors`, `keepout_zones`, `separation_rules`, `high_speed_nets`, `net_classes`, `plane_nets`) and `manifest.json` (`packages`, `rigid_groups`), directly compatible with the placement/EMC/routing engines ported from `../OBD2`.
* **Reusable Algorithmic Engines + KiCad CLI Adapter:**
  * Core engines ported from `../OBD2` (`pcb-placer` simulated annealing & `emc_physics`, `routing` FastRoute runner & DSN patcher, `pcb-synthesizer` closed-loop & `dsn_metrics`, `pcb-stitcher`, `buck-compensation`) remain pure, EDA-agnostic Python modules.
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
├── TODO.md
├── src/prompt2gerber/
│   ├── cli/                     # Typer CLI entry point (--init, pipeline, kb, pcb ui, mcp commands)
│   ├── kb.py                    # Curated PCB knowledge base loader & search
│   ├── mcp_server.py            # Local JSON-RPC 2.0 stdio MCP server (`prompt2gerber mcp`)
│   ├── pcb_inspect.py           # Turnkey local PCB region & DRC inspector (`pcb inspect`)
│   ├── pcb_ui.py                # Local interactive macro PCB layout web/SVG UI (`pcb ui`)
│   ├── enclosure_ui.py          # Local Three.js 3D PCB + enclosure fit viewer (`enclosure ui`)
│   ├── schemas/                 # Pydantic models & JSON schemas (netlist, constraints, manifest)
│   ├── engines/                 # Pure algorithmic engines ported from OBD2 (placer, emc, dsn, fanout, stitcher, enclosure)
│   ├── kicad/                   # Isolated KiCad CLI / file adapter (replaces EasyEDA bridge)
│   └── templates/               # Packaged PCB workspace & agent templates (--init --agent)
├── data/
│   ├── blocks/                  # KiCad 10-compatible pre-routed reference circuit blocks (`*.kicad_blocks/`)
│   ├── components/              # Family-organized component DB (`<family>/`, `catalog.json`, `README.md`)
│   ├── footprints/              # Builtin custom/patched `.kicad_mod` overrides
│   └── knowledge/               # Curated PCB design rules, design-rules.json, and sources.md
└── tests/                       # Unit and integration tests
```

## Reference Circuit Blocks (Hard Macros)

`prompt2gerber` supports **pre-placed, pre-routed reference circuit blocks** (hard macros) stored in the native **KiCad 10 `.kicad_blocks`** directory format (`data/blocks/<family>.kicad_blocks/<name>.kicad_block/`, with workspace overrides in `libs/blocks/`).

Unlike schematic-only templates, a reference block preserves validated component placement and **locked internal copper** (hot-loop tracks, GND/thermal vias, copper zones, and keepouts) while expanding into individual real components for ERC, BOM, and Pick & Place (CPL):

* **Declarative instantiation in `netlist.json`:**
  ```json
  "blocks": [
    {
      "id": "BUCK1",
      "block": "power/tps54331_buck",
      "params": { "vin_v": 12.0, "vout_v": 5.0, "iout_a": 2.0 },
      "ports": { "VIN": "VIN_12V", "VOUT": "VOUT_5V", "GND": "GND" },
      "side": "top"
    }
  ]
  ```
* **Deterministic sizing:** Blocks can hook into pure-Python sizing engines (e.g., `power/tps54331_buck` automatically computes E96 feedback dividers, inductor value, and Type II compensation via `buck_compensation.py` per `power-007`).
* **Rigid placement & protected routing:** Pipeline 2 collapses each block into a single rigid super-component during simulated annealing (supporting `0/90/180/270°` rotation, optional `anchor`, and `side: "bottom"` flip), then injects its transformed locked tracks, vias, zones, and keepouts into `.kicad_pcb` before Specctra DSN export so FastRoute routes around the block without disturbing internal copper (`power-004`).
* **Multi-layer variants & stackup role remapping:** Each block provides a universal `default.kicad_pcb` (`F.Cu` + through-hole vias, compatible with 2L/4L/6L+) and optional layer-specific variants (e.g., `4l.kicad_pcb`). Copper layers map via semantic roles (`TOP_SIG`, `ADJ_GND`, `PWR_PLANE`, `BOT_SIG`, `REF_GND`) per `stackup-003` so internal layers remap automatically across 2L, 4L, and 6L+ stackups and bottom-side flips.
* **Discovery:** Browse blocks via `prompt2gerber blocks list` / `blocks search "<query>"` / `blocks show <id>` or MCP tools `blocks_search` / `blocks_show`. See [data/blocks/README.md](data/blocks/README.md) to author custom blocks in KiCad 10.

## MCP Server Integration

`prompt2gerber` ships a zero-dependency JSON-RPC 2.0 stdio MCP server (`prompt2gerber mcp`) exposing `search`, `component_lookup`, `component_fetch_datasheet`, `pins`, `blocks_search`, `blocks_show`, `sch_build`, `pcb_build`, `build`, `pcb_check`, `pcb_inspect`, `kb_search`, and `kb_show`:

* **Project-local agents (`claude`, `cursor`, `copilot`):** `--init` automatically creates `.mcp.json`, `.cursor/mcp.json`, or `.github/mcp.json`.
* **Global-config agents (`antigravity`, `windsurf`, etc.):** Register the server once with:

```bash
prompt2gerber mcp install --agent antigravity
```

## Prompt Examples

See [docs/prompt-examples.md](docs/prompt-examples.md) for concise, intent-first prompt examples that produce clean `netlist.json` and `constraints.json` contracts.

## Project Status

Active Alpha release (all core Steps 1–6 completed). See [CHANGELOG.md](CHANGELOG.md) for release notes and [TODO.md](TODO.md) for open backlog items.

## Bug Reports & Contributing

Found a bug or unexpected behavior? Please [open an issue](https://github.com/nitrogene/prompt2gerber/issues/new/choose) and include the output of `prompt2gerber doctor`.
Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for setup and guidelines, and [SECURITY.md](SECURITY.md) for security disclosures.

## License

Dual-licensed under **Apache License 2.0** (software and tooling, see [LICENSE](LICENSE)) and **CERN-OHL-P v2** (hardware designs, see [LICENSE-HARDWARE.md](LICENSE-HARDWARE.md)).
