# Project Instructions

- **Language:** All documentation, code, comments, and identifiers (variables, functions, classes) must be written in English.
- **Distribution:** `prompt2gerber` is a Python CLI package installed via `uv tool` (e.g., `uv tool install --editable .`). It scaffolds standalone PCB workspaces via `prompt2gerber --init <Project> --agent <Agent>`.
- **Repository Structure:**
  - `src/prompt2gerber/`: Python package source (`cli/`, `schemas/`, `engines/` for pure ported algorithms, `kicad/` for isolated KiCad CLI adapters, and `templates/` for `--init`).
  - `data/components/`: Human-reviewed JSON definitions for complex components extracted from datasheets.
  - `tests/`: Unit and integration tests (keep generated test outputs out of the repository root).
- **Generated PCB Workspace Structure:** Any workspace initialized by `--init` must follow the standard KiCad layout (`libs/`, `docs/`, `routing/`, `fab/gerbers/`, `fab/reports/`, `netlist.json`, `constraints.json`, `manifest.json`, and agent-specific adapter files).
- **Progress Tracking:** Keep `TODO.md` (operational backlog) synchronized. Only mark tasks `[x]` after real verification (tests and CLI execution).
- **Releases & Changelog:** Every new release tag (`vX.Y.Z`) **must** have a matching `## [X.Y.Z]` entry in `CHANGELOG.md`, matching version in `pyproject.toml` and `src/prompt2gerber/__init__.py`, and an updated `uv.lock` (`uv lock`) before tagging.
- **Prompt Examples & Benchmark Sync:** Whenever updating `docs/prompt-examples.md`, re-running benchmark workspaces under `sandbox-agent/`, or preparing a release tag, run `python scripts/check_prompt_examples.py` (add `--strict` to fail on drift, `--copy-assets` to sync missing 3D renders to `docs/assets/`) so table metrics, statuses, anchors, and renders stay aligned with `build_history.jsonl`.
- **Migration Audit Maintenance:** Whenever new schema fields, constraints, or workflow rules are added (e.g., `constraints.json` / `netlist.json` requirements or `agent_instructions.md.tmpl` guidelines), update `src/prompt2gerber/migration_audit.py` (`audit_workspace_migration`) so `prompt2gerber --update` and `pcb build` surface actionable migration checks for existing workspaces.
- **Knowledge Base Traceability:** Every new or modified domain/EDA rule, numeric threshold, or placement/routing heuristic in `src/prompt2gerber/` must reference its `rule_id` in `data/knowledge/` (and `data/knowledge/rules/design-rules.json` via `kb.get_rule_thresholds`). If no matching rule exists yet, add a sourced rule to the appropriate `data/knowledge/<topic>/README.md`, `data/knowledge/sources.md`, and `design-rules.json`.
