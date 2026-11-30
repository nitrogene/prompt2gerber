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

## Step 4 — Pipeline 1: `netlist.json` → Schematic & ERC
- [ ] Implement `netlist.json` -> `.kicad_sch` / SKiDL netlist generator + ERC (`kicad-cli sch erc`).
- [ ] Add component-group validation rules and port analog sizing helpers (`buck-compensation`, `ratio-solver`).

## Manual Notes / Backlog
<!-- Add manual tasks and ideas below -->
- [ ] Optional GitHub PR contribution workflow for approved components (`prompt2gerber components contribute <file.json>` / `approve --pr` via `gh` CLI).
