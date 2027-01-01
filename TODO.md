# TODO

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Active Backlog

### Component Catalog & Verification
- [ ] **Automated component verification pipeline (`prompt2gerber components verify`):** Deterministically cross-check `data/components/**/*.json` (and `libs/components/*.json`) against official KiCad symbol pinouts (`get_symbol_pins`), `.kicad_mod` pad numbers/thermal pads, reachable datasheet PDFs (MPN/package presence), and rating bounds, plus an optional independent LLM PDF cross-check; classify each part as Green (auto-verified), Amber (targeted diff + PDF page citations for quick human sign-off), or Red (blocking error), replacing heavy manual datasheet review.
- [ ] **Verification-status default policy (`--strict-reviewed` / `--allow-unreviewed`):** Switch `--strict-reviewed` (now available as opt-in alongside `build_report.md` / `build_report.json` unreviewed listings) to default-on with `--allow-unreviewed` once catalog definitions and reference blocks are validated via `components verify`.
- [ ] **Optional API-key supplier providers v2 (`component_lookup.py`):** Add optional env-var-configured `ComponentProvider` implementations for official DigiKey, Mouser, Nexar/Octopart, and LCSC APIs (graceful no-op when unconfigured).
- [ ] **GitHub PR contribution workflow (`components contribute` / `approve --pr`):** Optional contribution flow via `gh` CLI for approved components and missing `.kicad_mod` / `.step` assets from `libs/footprints/` into `data/footprints/`, with official KiCad footprints taking precedence and marking superseded community footprints `deprecated`.

### Routing & Reference Blocks
- [ ] **6-layer HDI routing convergence (`BgaRfBenchmark`, `LogicAnalyzer16`):** Currently `0/1` on both boards (`19/19` zero DRC violations, total unconnected `107 -> 2`, `-98.1%`). Remaining items to investigate:
  - `BgaRfBenchmark` (`0/1`, `max_decoupling=7.45 mm`, `SMPS=3.08 nH`): single blocked row-2 ball `U2.B10` (`CLK_100M_FPGA -> R_CLK.2`) on `csfBGA285` (0.4 mm pitch) — inspect dog-bone escape via placement in `fanout.py`.
  - `LogicAnalyzer16` (`0/1`, `max_decoupling=4.62 mm`, `esd_offline=0`): single congested net `FIFO_D20` (`U1.93 -> U3.64`, `length=15.6 mm`) — check local escape margin / rip-up priority between `ECP5` and `FT601Q`.
- [ ] **Reference circuit blocks catalog expansion & PCB snippet extraction (`data/blocks/`):** Expand the library of validated pre-placed/pre-routed blocks (e.g., LDO, USB-C + CC + inline ESD, crystal + load caps, CAN/RS485 transceiver + TVS) on top of the existing `data/blocks/` engine, and add a helper to extract validated sub-circuits from `.kicad_pcb` boards into reusable block definitions (`data/blocks/` or `libs/blocks/`).

### Maintainability & CI
- [ ] **Large-module decomposition (`pipeline2.py`, `annealer.py`):** Continue splitting `run_pipeline2()` (~700 lines) and `annealer.py` (~1 600 lines) into cohesive, unit-testable sub-modules.
- [ ] **CI KiCad E2E smoke test (`.github/workflows/ci.yml`):** Evaluate running a headless KiCad end-to-end smoke test on pull requests.
