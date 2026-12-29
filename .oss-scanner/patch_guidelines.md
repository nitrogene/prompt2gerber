# How we would like patches made

## Size and scope of a fix
- Fix the underlying bug class cleanly in shared helpers (for example `ui_security.py` or `_resolve_mcp_workspace()` in `mcp_server.py`) rather than only patching a single call site, while avoiding unrelated refactoring.
- Keep backward compatibility with existing workspace schemas (`netlist.json`, `constraints.json`, `manifest.json`) and CLI flags unless a breaking change is strictly required for security.

## Code style
- Target Python 3.13+ with type annotations (`from __future__ import annotations`).
- Follow the repository `ruff` (line length 100) and `mypy` (`mypy src/prompt2gerber`) configurations in `pyproject.toml`.
- Write all code, comments, and docstrings in English. Add brief comments only where security rationale is non-obvious.
- Do not introduce new third-party runtime dependencies unless strictly necessary.

## Tests
- Add a focused `pytest` regression test in the nearest existing test file under `tests/` (e.g., `tests/test_mcp_server.py`, `tests/test_pcb_ui.py`, `tests/test_bringup_ui.py`, `tests/test_router.py`).
- Verify `pytest -q`, `ruff check src tests`, and `mypy src/prompt2gerber` all pass offline.

## Branch and commit message
- Target the `master` branch.
- Use Conventional Commits style for the subject line (e.g., `fix(security): prevent symlink escape in MCP workspace confinement`).
