# Project Roadmap (TODO)

## Step 1 — CLI Foundation & Toolchain ✅ Done
- [x] Initialize `pyproject.toml` (`typer`, `pydantic`, `skidl`, `platformdirs`, `pytest`, `ruff`) and verify `uv tool install --editable .`.
- [x] Implement `prompt2gerber doctor` (auditing Python, `skidl`, `kicad-cli`, KiCad libraries, Java 25+, FreeRouting) and `prompt2gerber cache path/clean`.
- [x] Port `jre_manager.py` and `router.py` from `../OBD2`.
- [x] Evaluate `skidl` vs `atopile` and lock in `skidl`.
- [x] Add baseline GitHub Actions CI (`.github/workflows/ci.yml`).
- [x] Validate end-to-end `prompt2gerber smoke` (`skidl` -> `.kicad_pcb` -> `kicad-cli` Gerbers + drill + SVG).

## Step 2 — JSON Schemas, Component DB & `--init` Scaffolder ✅ Done
- [x] Define Pydantic models and JSON schemas (`netlist.json`, `constraints.json`, `manifest.json`) aligned with `../OBD2`.
- [x] Build searchable lazy-cached index of standard KiCad symbols and footprints (`prompt2gerber search`).
- [x] Seed `data/components/` from `../OBD2` datasheets (links + human-reviewed JSON) and bundle in wheel.
- [x] Implement `prompt2gerber --init <Project> --agent <Agent>` with packaged templates (`antigravity`, `claude`, `copilot`, `mistral`, `codex`, `cursor`, `windsurf`).
- [x] Implement deterministic component DB workflow (`components sync`, lazy `datasheet`, `validate`, `approve`) and scaffolded `datasheet-extract` agent skill (`--init`).

## Step 3 — Pipeline 2: Schematic / Netlist → PCB → Gerber ✅ Done
- [x] Implement isolated `kicad/` adapter (geometry extraction, `.kicad_pcb` build/placement, DSN export, SES import, `kicad-cli pcb drc`, Gerber/Excellon + SVG export, stitching vias, clean silkscreen).
- [x] Port pure engines and unit tests from `../OBD2` (`emc_physics.py`, simulated annealing `annealer.py`, `dsn_patcher.py`, `dsn_metrics.py`, `stitcher.py`).
- [x] Validate end-to-end `prompt2gerber pcb build` with 0 DRC errors, SES metrology, and GND stitching vias.

## Step 4 — Pipeline 1: `netlist.json` → Schematic & ERC ✅ Done
- [x] Implement `netlist.json` -> `.net` + `.kicad_sch` (SKiDL) compiler and `kicad-cli sch erc` (`prompt2gerber sch build`).
- [x] Add component-group validation rules (`group_rules.py`) and port analog sizing helper (`buck_compensation.py` / `prompt2gerber analog buck`).

## Step 5 — LLM Integration & Automated Repair Loop ✅ Done
- [x] Implement agnostic LLM client (`OpenAICompatibleClient`) producing `netlist.json` from natural-language prompt + component catalog context.
- [x] Implement automated repair loop feeding Pydantic / group-rule / ERC errors back to LLM (`<= 3` retries) and syncing `board_hints` to `constraints.json`.

## Step 6 — Full Orchestration, Multi-Agent Adapters & Quality Suite ✅ Done
- [x] Implement unified `prompt2gerber generate "..."` and `prompt2gerber build` commands (Prompt -> Pipeline 1 -> Pipeline 2 -> `build_report.json` / `build_report.md`).
- [x] Finalize multi-agent adapter templates (`agent_instructions.md.tmpl`), integration test suite (`test_step6_integration.py`), and GitHub Release workflow (`.github/workflows/release.yml`).

## Manual Notes / Backlog
<!-- Add manual tasks and ideas below -->
- [ ] Optional GitHub PR contribution workflow for approved components (`prompt2gerber components contribute <file.json>` / `approve --pr` via `gh` CLI).
