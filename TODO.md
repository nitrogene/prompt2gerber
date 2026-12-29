# TODO

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Bugs to Fix

- [x] **Premature retry abort on `blocked` diagnosis (`pipeline2.py`):** Confirmed on `MotorDriver`, `LoRaNode`, and `IndustrialEth` — removed early `break` so remaining placement attempts run instead of aborting after Attempt 1/3 or 2/3.
- [x] **BGA `GND` island-bridge DRC rollback (`pipeline2.py`):** Back up `.kicad_pcb` before `add_island_bridges()` and roll back automatically if the bridge introduces any new DRC violation (seen on `BgaRfBenchmark`).
- [x] **False `MH`-in-keepout conflict on unanchored footprints (`annealer.py`):** `find_fixed_constraint_conflicts()` now checks `constraints.keepout_zones` only, avoiding false positives from unanchored footprints placed provisionally on the initial grid (seen on `LoRaRfDiscrete`: `J_UFL` vs `MH4`).
- [x] **Asset promotion & `TJA1051T-3` symbol fix (`data/`):** Promoted `sn74lvc1t45dbvr.json`, `bq7692003pw.json`, `ESSOP-10-1EP_3.9x4.9mm_P1mm.kicad_mod`, updated `csfBGA285_10x10mm_P0.5mm.kicad_mod`, `Custom_MixedSignal.kicad_sym`, `SAE_J1962M_16Pin_RA.wrl`, and fixed `tja1051t-3-1j.json` symbol (`TJA1051T_3` → `TJA1051T-3`).
- [x] **Isolated ground `PWR_FLAG` (`sch_compiler.py`):** Auto-emit `PWR_FLAG` for isolated ground nets (`GND_ISO`, `GNDA`, `AGND`, `PGND`, `GNDD`, `DGND`, `VSS`, `GND_*`, `*_GND`) so `IndustrialCtrl` passes ERC with 0 errors.
- [x] **Multi-unit symbols (`sch_layout.py`):** Extract pins per `<name>_<unit>_<style>` sub-symbol (including `extends` inheritance) and place one `(symbol ... (unit U))` instance per unit so multi-unit parts (`TLP291-4`, `MCP6004`) no longer overlay pins on unit `A` (verified with `kicad-cli sch erc`: 0 errors).
- [x] **Via outer-radius `edge_clearance` (`fanout.py`):** Changed `edge_margin` from `max(edge_clearance_mm, via_radius + 0.2)` to `edge_clearance_mm + via_radius + 0.1` so the outer copper edge of every fanout via respects `edge_clearance_mm`.
- [x] **Mounting-hole exclusion margin (`annealer.py`):** Widened `_collect_obstacle_rects()` mounting-hole exclusion buffer from `0.5 mm` to `0.75 mm` to prevent tight `J_PROTO` ↔ `MH1` collisions.
- [x] **Logging & metrics cleanup (`cli/pcb.py` / `pipeline2.py`):** Fall back to `emc_metrics["max_decoupling_mm"]`/`["max_decoupling_nh"]` when `decoupling_over_limit` is empty (`ClimaStick`), and always emit `[EMC]` when `max_decoupling_mm > 0`.
- [x] **Discrete RF ordered chain placement (`annealer.py`):** Added `if-007` ordered inline cohesion for RF chains (`RF IC → RF switch/balun → pi-network → SMA/U.FL`) and pre-indexed pad-to-pad HF decoupling with gentle inner pull (`power-001`) in both `_evaluate()` and `_IncrementalEvaluator` (zero cost on non-RF boards).
- [x] **Silkscreen crowding on dense central clusters (`pcb_adapter.py`):** Expanded `polish_board_dfm()` candidate rings up to `4.2×` in 8 directions with a body-relaxed fallback pass (still avoiding pads/vias, board edges, and other reference labels); verified on `Bms3S` (`silkscreen_moved=34`) and `OBD2Scanner` (`silkscreen_moved=46`).

## Backlog

- [ ] **Component validation UI helper (`components ui` / to be defined):** Interactive local web UI to inspect, cross-check against datasheets/footprints/symbols, and approve `data/components/**/*.json` definitions (`reviewed_by_human: true`).
- [ ] **Component pin/symbol/footprint deterministic validation (`schemas/`, `llm/client.py`):** Provide pinouts of selected components in `build_netlist_context()` (or two-pass selection + wiring) and validate every pin, symbol, and footprint in `netlist.json` against `data/components/` and KiCad libraries before ERC.
- [ ] **Human-review enforcement (`reviewed_by_human`):** Surface all `reviewed_by_human: false` components clearly in `build_report.md` and add a strict opt-in/default policy (`--allow-unreviewed` / `--strict-reviewed`) once existing catalog definitions are reviewed.
- [ ] **LLM repair loop hardening (`llm/repair.py`, `llm/client.py`):** Catch transient HTTP/network (`HTTPError`, `URLError`) and malformed-response (`KeyError`) errors with bounded retries, write `netlist.json` atomically via a temporary file only after ERC passes, replace raw ERC dumps with structured/explained feedback plus a final failure summary, and log when `_sync_board_hints_to_constraints` updates `constraints.json`.
- [ ] **Maintainability & test coverage (`annealer.py`, `pipeline2.py`, `anchor_check.py`, `sch_compiler.py`):** Split large modules (`annealer.py`, `run_pipeline2`) into smaller step-level helpers and raise unit/integration coverage on `anchor_check.py` and `sch_compiler.py`.
- [ ] **CI, release & Python compatibility (`.github/workflows/`, `pyproject.toml`):** Run `mypy` in `release.yml`, pin GitHub Actions to commit SHAs (including PyPI publish), test wheel installation in CI (verifying bundled `data/symbols/`), and test or cap upper Python versions (`h5py` via `skidl` on Python >3.13).
- [ ] Optional GitHub PR contribution workflow for approved components & custom footprints/3D models (`prompt2gerber components contribute <file.json>` / `approve --pr` via `gh` CLI), including missing `.kicad_mod` / `.step` assets from `libs/footprints/` into `data/footprints/`, with official KiCad footprints taking precedence and marking superseded community footprints `deprecated`.
