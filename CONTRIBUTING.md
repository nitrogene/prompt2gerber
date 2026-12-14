# Contributing to `prompt2gerber`

Thank you for your interest in contributing to `prompt2gerber`!

## Development Setup

`prompt2gerber` uses [`uv`](https://docs.astral.sh/uv/) for dependency and environment management.

```bash
# Clone and install dev dependencies
git clone https://github.com/nitrogene/prompt2gerber.git
cd prompt2gerber
uv sync --dev

# Optional: install the CLI globally in editable mode
uv tool install --editable .
```

## Running Checks

Before opening a pull request, make sure linting, type checking, and tests pass:

```bash
uv run ruff check src tests
uv run mypy src/prompt2gerber
uv run pytest -v
```

## Coding & Repository Conventions

- **Language:** All code, comments, docstrings, identifiers, and documentation must be written in English.
- **Commits:** Follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- **Tests:** Add unit/integration tests under `tests/` and keep generated test artifacts out of the repository root.
- **Migration Audit:** If you add or modify workspace schema fields, constraints, or workflow rules, update `src/prompt2gerber/migration_audit.py`.
- **Knowledge Base Traceability:** New or modified EDA rules, numeric thresholds, or placement/routing heuristics in `src/prompt2gerber/` should reference a `rule_id` in `data/knowledge/` and `data/knowledge/rules/design-rules.json`.

## Release Checklist (Maintainers)

Every release tag (`vX.Y.Z`) requires:

1. Matching version in `pyproject.toml` and `src/prompt2gerber/__init__.py`
2. A `## [X.Y.Z]` entry in `CHANGELOG.md`
3. An up-to-date `uv.lock` (`uv lock`)
