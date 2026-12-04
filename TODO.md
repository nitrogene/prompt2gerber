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
- [x] **[I2]** Enforce strict `uv sync --locked --dev` in `.github/workflows/ci.yml` and add an `ubuntu-latest` matrix job for lint and unit tests.
- [ ] **[M1]** Split `src/prompt2gerber/cli.py` into focused Typer sub-modules (`cli/`).
- [x] **[M2]** Update `README.md` status badge/section from `Planning` to `Alpha` linking to `CHANGELOG.md`.
- [x] **[M3]** Memoize `_component_half_extents` per `(ref, rot)` inside `place_board()` (`src/prompt2gerber/engines/placer/annealer.py`).
- [ ] **[M5]** Detect FreeRouting convergence/stagnation (terminate early when `unrouted`/`violations`/`score` stop improving across consecutive passes in `src/prompt2gerber/engines/freerouting/router.py`).
- [ ] **[M6]** Reduce `kicad-cli` invocations at the end of Pipeline 2 (make SVG export optional in fast mode and measure cost).
- [ ] **[M7]** Add `--fast` / `--thorough` CLI presets for `pcb build`, `build`, and `generate`.
- [ ] Add `prompt2gerber do "<change>"` command for incremental edits to existing `netlist.json` / `constraints.json` before re-running `build` (preserving unchanged design intent, e.g. `prompt2gerber do "change fabricator"`).
- [x] Export PCBA assembly deliverables in Pipeline 2: Pick-and-Place CPL (`kicad-cli pcb export pos`) + BOM CSV + 3D STEP model (`kicad-cli pcb export step`) under `fab/`.
- [ ] Expose a local MCP server (`prompt2gerber mcp`) providing typed tools (`search`, `pins`, `sch_build`, `pcb_build`, `build`) for IDE agents.
- [x] Evaluate and benchmark Rust-based Specctra DSN/SES autorouter alternatives (`parisxmas/fastroute`, `h3ll5ur7er/traxide`, `topola`) against Java FreeRouting (e.g. on `MonNouveauPCB.dsn`), and support configurable router backends (`--router freerouting|fastroute|traxide`).
- [ ] Add cross-platform support for macOS and Linux (KiCad CLI/library discovery, portable JRE/router runtime downloads, and multi-OS CI verification).
- [x] Auto-scale simulated annealing iterations in `place_board()` to component count (e.g., `max(iterations, len(movable) * 150)`) so dense 50+ part boards converge without requiring `--iterations 12000`.
- [x] Support fabricator profiles from the start (`fabricator_profile` in `constraints.json` / `--fab jlcpcb|pcbway|oshpark` in `--init` & `pcb build`) to enforce manufacturer-specific DRC/router constraints (min track width, min clearance, via drill/annular ring, copper-to-edge clearance).
