# Threat Model for `prompt2gerber`

## What this project does and where untrusted input enters

`prompt2gerber` is a CLI-first Python 3.13 toolchain and AI-agent workspace scaffolder that converts structured JSON PCB specifications (`netlist.json`, `constraints.json`, `manifest.json`, `bringup.json`, component JSON definitions) into KiCad schematics, PCB layouts, Specctra DSN/SES files, Gerber/drill fabrication outputs, interactive local web UIs, and 3D enclosure previews.

Untrusted or semi-trusted inputs can enter through:

1. **Workspace files & EDA artifacts** (`netlist.json`, `constraints.json`, `manifest.json`, `bringup.json`, KiCad S-expression `.kicad_sch`/`.kicad_pcb`/`.kicad_mod`/`.kicad_sym` files, Specctra `.dsn`/`.ses` files, component JSON files under `data/components/` or user cache) — e.g., when a user or AI agent builds or inspects a shared/third-party PCB workspace.
2. **Local MCP stdio server (`src/prompt2gerber/mcp_server.py`)** — JSON-RPC 2.0 tool calls from AI agents invoking `sch_build`, `pcb_build`, `build`, `pcb_check`, `pcb_inspect`, `search`, `pins`, `kb_search`, etc. When `PROMPT2GERBER_MCP_ROOT` is set, all workspace paths must remain strictly confined within the configured root(s).
3. **Local interactive web UIs (`src/prompt2gerber/pcb_ui.py`, `src/prompt2gerber/bringup_ui.py`, `src/prompt2gerber/enclosure_ui.py`, `src/prompt2gerber/ui_security.py`)** — Local HTTP servers bound to `127.0.0.1` by default, exposed to any browser tab on the user's machine (CSRF, DNS rebinding, XSS via untrusted workspace/component data rendered into HTML/SVG/JS, body size DoS).
4. **External binary downloads & archive extraction (`src/prompt2gerber/engines/freerouting/fastroute_manager.py`)** — Downloads prebuilt FastRoute release archives over HTTPS, verifies pinned SHA-256 digests, and extracts `.tar.gz`/`.zip` archives into the user cache directory.
5. **Subprocess invocations (`src/prompt2gerber/kicad/`, `src/prompt2gerber/engines/freerouting/router.py`, `src/prompt2gerber/doctor.py`)** — Invokes `kicad-cli` and `fastroute` with workspace paths and arguments derived from project configuration.
6. **LLM / HTTP client integration (`src/prompt2gerber/llm/`)** — Calls configured LLM endpoints and parses structured repair responses.

## Components that matter most / least

- **Highest priority (in scope):**
  - `src/prompt2gerber/mcp_server.py` (workspace confinement bypasses when `PROMPT2GERBER_MCP_ROOT` is set, path traversal, arbitrary file read/write, command/argument injection)
  - `src/prompt2gerber/ui_security.py`, `pcb_ui.py`, `bringup_ui.py`, `enclosure_ui.py` (CSRF, `Host`/`Origin` validation bypass, DNS rebinding, stored/reflected XSS in generated HTML/SVG/JS, path traversal in static/API routes)
  - `src/prompt2gerber/engines/freerouting/fastroute_manager.py` (archive extraction path traversal / symlink escape, checksum verification bypass, TOCTOU, unsafe URL handling)
  - `src/prompt2gerber/kicad/` and `src/prompt2gerber/engines/freerouting/router.py` (command/argument injection into `kicad-cli` or `fastroute`, S-expression injection / parser bugs causing arbitrary file writes or escapes)
  - `src/prompt2gerber/scaffolder.py`, `pipeline1.py`, `pipeline2.py`, `orchestrator.py`, `schemas/` (path traversal in workspace scaffolding or output generation, unsafe deserialization)
- **Lower priority (still in scope):**
  - Pure geometric/EDA algorithms in `src/prompt2gerber/engines/placer/`, `fanout.py`, `stitcher.py`, `enclosure.py`, `analog/` (only security-relevant if untrusted input triggers unbounded resource consumption / ReDoS / crash on malformed workspace files).
- **Out of scope:**
  - Third-party dependencies (`skidl`, `pydantic`, `typer`, `kicad-cli`, `fastroute` binary internals).
  - Test fixtures and developer scripts (`tests/`, `scripts/`).
  - Static documentation and component/knowledge data files (`docs/`, `data/`), except where parser code in `src/prompt2gerber/` unsafely loads them.

## How to exercise it

- Full unit test suite (runs offline): `pytest -q`
- Static analysis & type checking: `ruff check src tests` and `mypy src/prompt2gerber`
- CLI entry point: `prompt2gerber --help`
- Key security test suites: `tests/test_mcp_server.py`, `tests/test_pcb_ui.py`, `tests/test_bringup_ui.py`, `tests/test_v024_review_fixes.py`, `tests/test_router.py`, `tests/test_scaffolder.py`

## How you rate severity

- **Critical:** Remote code execution or arbitrary command execution when opening/building an untrusted PCB workspace, visiting a malicious webpage while a local UI is running (CSRF/DNS rebinding leading to RCE or arbitrary file overwrite), or supply-chain checksum bypass in `fastroute_manager.py`.
- **High:** Bypass of `PROMPT2GERBER_MCP_ROOT` workspace confinement in `mcp_server.py`; path traversal / symlink escape allowing arbitrary file read or write outside the target workspace or cache directory; stored/reflected XSS in local web UIs (`pcb ui`, `bringup ui`, `enclosure ui`) that can steal `X-P2G-Token` or execute state-mutating actions; argument injection into `kicad-cli` or `fastroute`.
- **Medium:** Local web UI CSRF or `Host`/`Origin` check weaknesses without direct RCE/file overwrite; information disclosure of local files; ReDoS or unbounded memory/CPU DoS triggered by malformed workspace JSON or KiCad S-expression files.
- **Low:** Minor hardening gaps, defense-in-depth improvements, or issues requiring the user to explicitly pass unsafe flags (such as binding a local UI to `0.0.0.0`).

## Anything to leave alone

- Do not report that `prompt2gerber mcp` executes `kicad-cli` / `fastroute` or reads/writes inside the requested workspace when `PROMPT2GERBER_MCP_ROOT` is **unset** — this is documented expected behavior for trusted local AI agents (see `SECURITY.md`).
- Do not report that `inspect_fastroute_runtime()` prefers an existing `fastroute` binary already on `PATH` before the checksum-verified cache — this is intentional and documented in `SECURITY.md`.
- Do not report lack of authentication or TLS when a user explicitly binds a local UI to `0.0.0.0`; `SECURITY.md` documents that local UIs are intended for `127.0.0.1` only.
- Do not report missing KiCad / FastRoute binaries in the offline container environment; unit tests mock external EDA binaries.
