# TODO

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Active Backlog

### Component Catalog & Verification
- [ ] **Verification-status default policy (`--strict-reviewed` / `--allow-unreviewed`):** Switch `--strict-reviewed` (now available as opt-in alongside `build_report.md` / `build_report.json` unreviewed listings) to default-on with `--allow-unreviewed` once catalog definitions and reference blocks are validated via `components verify`.
- [ ] **Live integration test with free-tier supplier providers (`component_providers.py`):** Validate the optional v2 supplier adapters end-to-end against live free-tier/sandbox API keys (Mouser Search API, DigiKey Sandbox `DIGIKEY_SANDBOX=1`, Nexar free tier) and verify real-world pagination, rate limits, and package normalization.
- [ ] **GitHub PR contribution workflow (`components contribute` / `approve --pr`):** Optional contribution flow via `gh` CLI for approved components and missing `.kicad_mod` / `.step` assets from `libs/footprints/` into `data/footprints/`, with official KiCad footprints taking precedence and marking superseded community footprints `deprecated`.

### Datasheet
- [x] **Lot 1 — Verifiable proofs, SHA-256, secure download, blocking `approve` & MCP `component_verify`:**
  - Delegate `ensure_datasheet()` (`schemas/component_db.py`) to `fetch_datasheet_secure()` (`%PDF-` check, SSRF IP pinning, `datasheet_sha256` computation & revision-drift detection -> `AMBER` when PDF hash changes).
  - Add citation proofs (`cite: {page, quote}` / `{page, figure}`) and `datasheet_sha256` to `ComponentDefinition` (`DatasheetCitation`, `ordering_code`, `package_cite`, `ComponentPin.cite`).
  - Verify citations deterministically in `component_verify.py` (quote exists on cited page when `pypdf` is available, pin citation contains both pin number and name), add KiCad symbol pin-name cross-check with alias table (`VI`/`VIN`/`IN`, etc.), and validate pin count against package (thermal pad handled separately).
  - Make `components approve` run `verify_component` and refuse `red` status, require interactive human confirmation (remove `--yes` from `datasheet_extract_skill.md.tmpl`), and expose `component_verify` as an MCP tool in `mcp_server.py`.
- [x] **Lot 2 — Deterministic PDF extraction helpers (`components extract` & MCP primitives):**
  - Add optional `[extract]` dependency group (`pypdf` / `pdfplumber`, optional `pypdfium2` for local page-to-PNG rendering).
  - Implement deterministic page locator (pinout, package, abs-max/operating limits, typical application), table extraction without AI (`pdfplumber`), OCR warning on scanned PDFs, and local `datasheet_render_page(mpn, page)` PNG export so the calling multimodal agent inspects figures natively (zero external vision API, no copyrighted figure images committed to git).
  - Optional cross-check against external `easyeda2kicad` (AGPL-3.0, invoked externally as cross-check only, never as proof).
- [x] **Lot 3 — Structured `reference_circuits` & visual human review:**
  - Support structured `reference_circuits` (`source: {page, figure}`, `conditions`, `parts`, `nets`) in `ComponentDefinition` with deterministic node/pin consistency checks and side-by-side human review (extracted circuit vs rendered datasheet figure, discrepancies shown first).
- [ ] **Lot 4 — `netlist.json` compliance against validated `reference_circuits` & evaluation benchmark:**
  - Verify in `group_rules.py` / `pcb check` that `netlist.json` satisfies the component's validated reference circuit (required passives/decoupling present, mandatory pins connected).
  - Build an evaluation set of 10–20 manually verified components (LDO, buck, MCU, transceiver, ESD, including >= 1 scanned PDF and >= 1 multi-package part) to measure pin, value, and connection accuracy across changes.

### Routing & Reference Blocks
- [ ] **6-layer HDI routing convergence (`BgaRfBenchmark`, `LogicAnalyzer16`):** Currently `0/1` on both boards (`19/19` zero DRC violations, total unconnected `107 -> 2`, `-98.1%`). Remaining items to investigate:
  - `BgaRfBenchmark` (`0/1`, `max_decoupling=7.45 mm`, `SMPS=3.08 nH`): single blocked row-2 ball `U2.B10` (`CLK_100M_FPGA -> R_CLK.2`) on `csfBGA285` (0.4 mm pitch) — inspect dog-bone escape via placement in `fanout.py`.
  - `LogicAnalyzer16` (`0/1`, `max_decoupling=4.62 mm`, `esd_offline=0`): single congested net `FIFO_D20` (`U1.93 -> U3.64`, `length=15.6 mm`) — check local escape margin / rip-up priority between `ECP5` and `FT601Q`.
- [ ] **Reference circuit blocks catalog expansion & PCB snippet extraction (`data/blocks/`):** Expand the library of validated pre-placed/pre-routed blocks (e.g., LDO, USB-C + CC + inline ESD, crystal + load caps, CAN/RS485 transceiver + TVS) on top of the existing `data/blocks/` engine, and add a helper to extract validated sub-circuits from `.kicad_pcb` boards into reusable block definitions (`data/blocks/` or `libs/blocks/`).

### Maintainability & CI
- [ ] **CI KiCad E2E smoke test (`.github/workflows/ci.yml`):** Evaluate running a headless KiCad end-to-end smoke test on pull requests.
