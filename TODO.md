# Project Roadmap (TODO)

## Step 1 — CLI Foundation & Toolchain ✅ Done
- [x] Initialize `pyproject.toml` (`typer`, `pydantic`, `skidl`, `platformdirs`, `pytest`, `ruff`) and verify `uv tool install --editable .`.
- [x] Implement `prompt2gerber doctor` (auditing Python, `skidl`, `kicad-cli`, KiCad libraries, Java 25+, FreeRouting) and `prompt2gerber cache path/clean`.
- [x] Port `jre_manager.py` and `router.py` from `../OBD2`.
- [x] Evaluate `skidl` vs `atopile` and lock in `skidl`.
- [x] Add baseline GitHub Actions CI (`.github/workflows/ci.yml`).
- [x] Validate end-to-end `prompt2gerber smoke` (`skidl` -> `.kicad_pcb` -> `kicad-cli` Gerbers + drill + SVG).

## Step 2 — JSON Schemas, Component DB & `--init` Scaffolder
- [ ] Define Pydantic models and JSON schemas (`netlist.json`, `constraints.json`, `manifest.json`) aligned with `../OBD2`.
- [ ] Build searchable index of standard KiCad symbols and footprints.
- [ ] Implement CLI workflow for complex components: datasheet PDF -> LLM JSON extraction -> human review -> `data/components/`.
- [ ] Implement `prompt2gerber --init <Project> --agent <Agent>` with packaged templates (starting with `antigravity`).

## Manual Notes / Backlog
<!-- Add manual tasks and ideas below -->
