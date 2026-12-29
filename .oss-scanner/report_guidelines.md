# How we would like reports written

## Layout and length
- Keep each report concise (ideally under one page) with these sections in order:
  1. Summary
  2. Affected component and versions
  3. Attacker model and impact
  4. Reproduction / Proof of Concept
  5. Suggested fix

## What every report should state
- Exact file paths, symbol names, and line numbers in `src/prompt2gerber/`.
- The attacker's starting position (e.g., malicious workspace file, untrusted browser tab hitting `127.0.0.1`, MCP tool arguments with `PROMPT2GERBER_MCP_ROOT` set, or tampered archive).
- A minimal, self-contained Python or `pytest` reproducer that runs offline inside the container.
- The security boundary violated, referencing `threat_model.md` where applicable.

## Style
- One root cause per report; group identical instances of the same bug class across `pcb_ui.py`, `bringup_ui.py`, and `enclosure_ui.py` into a single report when they share a common root cause.
- Start the report title with the component or module name (e.g., `mcp_server: ...`, `ui_security: ...`, `fastroute_manager: ...`).
- Use clear, direct technical prose in English.
