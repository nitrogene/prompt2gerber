# Changelog

All notable changes to `prompt2gerber` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.1] - 2026-11-30

### Added
- PyPI package metadata (`authors`, `keywords`, `classifiers`, `urls`) in `pyproject.toml`.
- Automated PyPI Trusted Publishing (`publish-pypi` job) in `.github/workflows/release.yml`.

## [0.1.0] - 2026-11-30

### Added
- **CLI & Packaging (`uv tool`):** `pyproject.toml` with `prompt2gerber` entry point, `doctor` environment audit (`Python`, `skidl`, `kicad-cli`, KiCad libraries, `Java 25+`, `FreeRouting`), `cache path/clean`, and `smoke` end-to-end check.
- **Pydantic Schemas & Component DB:** `netlist.json` (`Netlist` with `power_rails`, `functional_blocks`, `nets`, `board_hints`), `constraints.json` (`BoardConstraints`), `manifest.json` (`PcbManifest`), and `data/components/` seeded from `../OBD2` datasheets with `components sync/datasheet/list/validate/approve`.
- **Lazy KiCad Indexer:** `prompt2gerber search` with lazy-cached indexing of KiCad symbol (`.kicad_sym`) and footprint (`.pretty`) libraries.
- **Multi-Agent Scaffolder (`--init <Project> --agent <Agent>`):** Generates standalone KiCad PCB workspaces with embedded agent instructions and `datasheet-extract` skill for `antigravity`, `claude`, `copilot`, `mistral`, `codex`, `cursor`, and `windsurf`.
- **Pipeline 1 (`sch build` / `sch generate`):** Deterministic component-group validation (`group_rules.py`), SKiDL `.net`/`.kicad_sch` compilation with automatic `PWR_FLAG`, `kicad-cli sch erc`, ported TPS54331 Type II buck compensation (`analog buck`), and agnostic LLM + ERC repair loop.
- **Pipeline 2 (`pcb build`):** Isolated KiCad `pcbnew` / `kicad-cli` adapter, ported EMC physics (`emc_physics.py`), simulated annealing placement (`annealer.py`), Specctra DSN net-class patching (`dsn_patcher.py`), headless FreeRouting CLI runner, SES metrology (`dsn_metrics.py`), GND stitching vias (`stitcher.py`), DRC check, and Gerber/Excellon/SVG export.
- **Unified Orchestration & CI/CD:** `prompt2gerber build` and `prompt2gerber generate` generating `fab/reports/build_report.json` and `build_report.md`, plus GitHub Actions CI (`ci.yml`) and tag-triggered Release (`release.yml`).
