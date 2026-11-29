# Roadmap — prompt2gerber

This roadmap breaks down the development of `prompt2gerber` (a `uv tool`-installable Python CLI package and PCB project scaffolder) into incremental, verifiable milestones, reusing and adapting the proven EDA-agnostic engines and JSON schemas from `../OBD2`.

---

## Step 1 — `uv tool` Packaging, Reproducible Environment & `skidl` / `ato` Evaluation ✅ Done (commit `7a8d410`)

**Goal:** Establish the installable Python CLI package and validate the KiCad + Freerouting CLI toolchain without EasyEDA.

* Initialize the Python package (`pyproject.toml` with `[project.scripts]`, `typer` CLI skeleton, test suite) and verify editable installation via `uv tool install --editable .`.
* Set up a baseline CI workflow (GitHub Actions: linting, unit tests via `uv run pytest`, and package build check).
* Set up a reproducible environment for `kicad-cli`, KiCad tools, and Freerouting CLI (porting `jre_manager.py` and `router.py` from `../OBD2/.agents/skills/freerouting/`).
* Run a comparative POC between **`skidl`** and **`atopile` (`ato`)** on a representative subcircuit (e.g., MCU + crystal + decoupling capacitors + voltage regulator) to evaluate subcircuit/group validation and KiCad export capabilities.

**Exit Criteria:** `prompt2gerber` runs globally via `uv tool` and executes an end-to-end smoke test that generates a minimal `.kicad_pcb` and exports Gerber + SVG/PNG previews via `kicad-cli`.

---

## Step 2 — JSON Schemas (`netlist.json`, `constraints.json`, `manifest.json`), Component DB & Initial `--init` ⏳ Planned

**Goal:** Lock down the Pydantic/JSON contracts (inspired by `../OBD2`), part resolution, and the `--init <Project> --agent <Agent>` scaffolder.

* Define strict Pydantic models (exporting JSON Schemas) aligned with `../OBD2/documents/`:
  * `netlist.json`: combining `bom.schema.json` + `semantics.schema.json` (`power_rails`, `functional_blocks`, `components`) with explicit pin-to-pin `nets`.
  * `constraints.json` & `manifest.json`: preserving `constraints.schema.json` (`board`, `anchors`, `keepout_zones`, `net_classes`, `plane_nets`) and `manifest.schema.json` (`packages`, `placement_constraints`, `rigid_groups`, `cem_target`).
* Build a searchable index of standard KiCad library parts.
* Implement the CLI workflow for complex components: *Manufacturer datasheet PDF → LLM-assisted JSON extraction → human review/approval* before adding to `data/components/`.
* Implement the initial **`prompt2gerber --init <Project> --agent <Agent>`** command using packaged templates (`importlib.resources`) to scaffold a standalone PCB workspace (`libs/`, `docs/`, `routing/`, `fab/`, `.gitignore`, base KiCad files) and an initial agent adapter (starting with `antigravity`).

**Exit Criteria:** A hand-authored `netlist.json` (e.g., 1 MCU + passives) inside a workspace created by `prompt2gerber --init NewPCB --agent antigravity` passes Pydantic validation and resolves all symbols and footprints cleanly.

---

## Step 3 — Pipeline 2: Schematic / Netlist → PCB → Gerber (Replacing EasyEDA) ⏳ Planned

**Goal:** Build the deterministic, CLI-only PCB layout, autorouting, and Gerber export pipeline by porting `../OBD2` engines onto the `kicad/` adapter.

* Implement the isolated `kicad/` adapter (footprint geometry extraction, `.kicad_pcb` generation/placement injection, DSN export, SES import, `kicad-cli pcb drc`, Gerber/Excellon + SVG/PNG export).
* Port pure engines and their existing unit tests from `../OBD2`:
  * `pcb-placer` (`simulated_annealing.py`, `emc_physics.py`, `score.py`, `size_estimator.py`, `label_placer.py`, `render_svg.py`, `audit_placement.py`).
  * `freerouting` (`dsn_patcher.py`, `dsn_updater.py`, `router.py`).
  * `pcb-synthesizer` (`dsn_metrics.py` + closed-loop feedback) and `pcb-stitcher` (`fanout_stitcher.py`, `island_bridger.py`).
* Output **Gerber RS-274X + Excellon drill files** into `fab/gerbers/` and **SVG/PNG** layer renders + DRC report into `fab/reports/`.

**Exit Criteria:** Given a multi-layer test netlist + `constraints.json`/`manifest.json`, the CLI produces a fabrication-ready Gerber/Excellon archive with 0 DRC errors.

---

## Step 4 — Pipeline 1: `netlist.json` → Schematic & ERC ⏳ Planned

**Goal:** Deterministically convert `netlist.json` into a valid, ERC-checked KiCad schematic.

* Implement the `netlist.json` → `.kicad_sch` generator (incorporating the `skidl` / `ato` / KiCad strategy chosen in Step 1).
* Add component-group validation rules (e.g., decoupling capacitors, pull-ups, power rails) and integrate analog sizing helpers ported from `../OBD2` (`buck-compensation`, `ratio-solver`).
* Run **`kicad-cli sch erc`** and parse errors/warnings into structured JSON under `fab/reports/`.

**Exit Criteria:** A valid `netlist.json` produces a `.kicad_sch` that passes `kicad-cli sch erc` with no critical errors.

---

## Step 5 — LLM Integration & Automated Repair Loop ⏳ Planned

**Goal:** Connect natural-language prompts to Pipeline 1 with self-healing validation.

* Implement an agnostic LLM client that receives the available component catalog context and outputs `netlist.json`.
* Build the automated repair loop: if Pydantic validation, group rules, or `kicad-cli sch erc` fails, feed the exact structured errors back to the LLM to fix `netlist.json` (with a configurable retry limit).

**Exit Criteria:** A natural-language prompt converges to an ERC-clean `netlist.json` and `.kicad_sch` within $\le 3$ iterations.

---

## Step 6 — Full Orchestration, Multi-Agent Adapters & Quality Suite ⏳ Planned

**Goal:** Unify both pipelines behind a single CLI command and finalize agent adapters.

* Implement the unified command (e.g., `prompt2gerber generate "..."`) chaining: Prompt → `netlist.json` → Pipeline 1 (Schematic + ERC) → Pipeline 2 (Placement + Freerouting + DSN Metrology + Stitching + DRC + Gerber/Excellon + SVG/PNG previews).
* Finalize `--agent` adapter templates (`antigravity`, `claude`, `cursor`, etc.) with the stabilized CLI commands and workflow instructions.
* Generate a build summary report (BOM, ERC/DRC status, layer previews).
* Add an integration test suite covering reference prompts from simple sensor breakouts to multi-layer MCU boards.
* Finalize CI/CD pipelines (GitHub Actions): automated KiCad/Freerouting integration tests and tagged release publishing (`uv build` / PyPI or GitHub Release) for `uv tool install prompt2gerber`.
