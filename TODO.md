# Project Roadmap (TODO)

## Step 1 — CLI Foundation & Toolchain ✅ Done
- [x] Initialize `pyproject.toml` (`typer`, `pydantic`, `skidl`, `platformdirs`, `pytest`, `ruff`) and verify `uv tool install --editable .`.
- [x] Implement `prompt2gerber doctor` (auditing Python, `skidl`, `kicad-cli`, KiCad libraries, Java 25+, FreeRouting) and `prompt2gerber cache path/clean`.
- [x] Port `jre_manager.py` and `router.py` from `../OBD2`.
- [x] Evaluate `skidl` vs `atopile` and lock in `skidl`.
- [x] Add baseline GitHub Actions CI (`.github/workflows/ci.yml`).
- [x] Validate end-to-end `prompt2gerber smoke` (`skidl` -> `.kicad_pcb` -> `kicad-cli` Gerbers + drill + SVG).

## Step 2 — JSON Schemas, Component DB & `--init` Scaffolder 🚧 In Progress
- [x] Define Pydantic models and JSON schemas (`netlist.json`, `constraints.json`, `manifest.json`) aligned with `../OBD2`.
- [x] Build searchable lazy-cached index of standard KiCad symbols and footprints (`prompt2gerber search`).
- [x] Seed `data/components/` from `../OBD2` datasheets (links + human-reviewed JSON) and bundle in wheel.
- [x] Implement `prompt2gerber --init <Project> --agent <Agent>` with packaged templates (`antigravity`, `claude`, `copilot`, `mistral`, `codex`, `cursor`, `windsurf`).
- [ ] Implement CLI workflow for complex components: datasheet PDF -> LLM JSON extraction -> human review -> `data/components/` (and GitHub sync).

## Manual Notes / Backlog
<!-- Add manual tasks and ideas below -->
