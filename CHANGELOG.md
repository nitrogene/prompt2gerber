# Changelog

All notable changes to `prompt2gerber` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **KiCad 10 Reference Circuit Blocks (`data/blocks/`, `schemas/block_db.py`, `engines/blocks.py`, `cli/blocks.py`, `mcp_server.py`):** Added declarative `netlist.json -> blocks` expansion with parametric sizing (`power/tps54331_buck`), multi-layer stackup role remapping (`stackup-003`), bottom-side flip support, rigid proxy placement, locked pre-routed copper/zone/keepout injection before DSN export, and CLI/MCP discovery (`blocks list/search/show`, `blocks_search`/`blocks_show`).
- **Provider-Agnostic Component Lookup & Secure Datasheet Fetch (`component_lookup.py`, `cli/components.py`, `mcp_server.py`, `component_db.py`):** Added keyless `component_lookup` (local DB + `jlcsearch` metadata with 24 h TTL cache, `package -> KiCad` footprint resolution, soft fabricator ranking hint), `component_fetch_datasheet`, and workspace-local `libs/components/*.json` overrides.
- **Hybrid Macro-Component Clustering & 2-Pass Decoupling Snap (`macro_clusters.py`, `annealer.py`, `post_passes.py`):** Added rigid `(IC, decoupling caps)` cluster moves during main annealing (`frac < 0.78`) with local relaxation, plus 2-pass `_snap_decoupling_caps()` and passive-slot swap fallback (`power-001`, `if-002`).
- **Targeted Congestion Rip-Up & Reroute (`pipeline2.py`, `pipeline2_helpers.py`):** Added `select_congestion_rip_nets()` and an in-loop targeted FastRoute rip-up pass for near-complete (`1–3` unrouted, `0` violations) boards before retrying full placement.
- **Pre-Flight Footprint & Pin Validation (`anchor_check.py`, `llm/client.py`):** Added Check #7 (`rules-001`) verifying footprint resolution and net connection pad numbers in `pcb check`, plus optional `selected_mpns` pinout injection in `build_netlist_context()`.
- **Verification-Status Reporting & `--strict-reviewed` (`pipeline1.py`, `orchestrator.py`, `cli/`):** Added `collect_unreviewed_items()` to list `reviewed_by_human=false` components and reference blocks in `build_report.md` / `build_report.json`, plus an opt-in `--strict-reviewed` flag on `sch build` and `build`.
- **Automated Component Verification Pipeline (`component_verify.py`, `cli/components.py`):** Added `prompt2gerber components verify` (`--mpn`, `--workspace`, `--check-urls`, `--llm`, `--strict`, `--json`) to deterministically cross-check `data/components/` and `libs/components/` against `.kicad_mod` pads/thermal pads, KiCad symbol pinouts (`get_symbol_pins` when KiCad is installed), rating bounds, optional SSRF-safe PDF fetches, and optional independent LLM PDF cross-checks (`--llm`) with Green / Amber / Red classification.
- **Optional API-Key Supplier Providers v2 (`component_providers.py`, `component_lookup.py`):** Added env-var-configured `MouserProvider` (`MOUSER_API_KEY`), `DigiKeyProvider` (`DIGIKEY_CLIENT_ID`/`SECRET`, `DIGIKEY_SANDBOX`), `NexarProvider` (`NEXAR_CLIENT_ID`/`SECRET`), and `LcscOfficialProvider` (`LCSC_API_KEY`) with graceful no-op when unconfigured and bounded HTTP response reads.
- **Datasheet Provenance, SHA-256 Drift, Blocking `approve` & MCP `component_verify` (`schemas/component_db.py`, `component_lookup.py`, `component_verify.py`, `cli/components.py`, `mcp_server.py`, `templates/datasheet_extract_skill.md.tmpl`):** Added `DatasheetCitation`, `datasheet_sha256`, `ordering_code`, `package_cite`, and `ComponentPin.cite`; delegated `ensure_datasheet()` to SSRF-safe `fetch_datasheet_secure()` (returning `sha256`); added SHA-256 revision-drift detection (`AMBER`), deterministic citation & PDF page-text checks, KiCad symbol pin-name alias cross-checks (`VI`/`VIN`, `GND`/`VSS`, etc.), and package pin-count checks in `component_verify.py`; made `components approve` run verification and block on `RED` errors; removed `--yes` auto-approval from `datasheet_extract_skill.md.tmpl`; and exposed `component_verify` as an MCP tool.
- **Deterministic PDF Extraction & Local Page Rendering (`datasheet_extract.py`, `pyproject.toml`, `cli/components.py`, `mcp_server.py`):** Added optional `[extract]` dependency group (`pypdf`, `pdfplumber`, `pypdfium2`), deterministic section locator (`pinout`, `package`, `abs_max`, `operating`, `typical_app`, `ordering`) with scanned-PDF warning, table extraction & cited pin candidate parser, local page-to-PNG rendering (`components render-page` / MCP `datasheet_render_page`, stored in user cache outside git for the calling agent's native vision), optional external `easyeda2kicad` subprocess cross-check helper, and CLI/MCP `components extract` / `datasheet_extract`.
- **Structured `reference_circuits` & Side-by-Side Human Review (`schemas/component_db.py`, `component_verify.py`, `datasheet_review.py`, `cli/components.py`, `mcp_server.py`):** Added `ReferenceCircuit` (`source`, `conditions`, `parts`, `nets`) to `ComponentDefinition`, deterministic node/part/pin/citation consistency checks in `component_verify.py`, and discrepancies-first side-by-side HTML/JSON review (`components review` / MCP `component_review`) comparing extracted pinout and reference circuits against locally rendered datasheet figure pages.
- **Reference-Circuit Netlist Compliance & Datasheet Evaluation Benchmark (`engines/group_rules.py`, `kicad/anchor_check.py`, `datasheet_eval.py`):** Added `check_reference_circuit_compliance()` in `validate_component_groups()` (`sch build` / `build`) and `check_constraints_preflight()` (`pcb check` / MCP `pcb_check`) to verify mandatory IC pins and required external passives against validated (`reviewed_by_human=true`) `reference_circuits`, plus a 12-component deterministic evaluation benchmark (`datasheet_eval.py`) spanning LDO, buck, MCU, transceiver, ESD, sensor, multi-package, and scanned-PDF cases.
- **Expanded Reference Circuit Blocks & `.kicad_pcb` Snippet Extractor (`data/blocks/`, `engines/block_extractor.py`, `cli/blocks.py`):** Added 4 pre-placed, pre-routed KiCad 10 blocks (`power/ams1117_ldo`, `interfaces/usbc_esd`, `clock/crystal_osc`, `interfaces/can_tja1051_tvs`) alongside `power/tps54331_buck`, and added `prompt2gerber blocks extract` (`extract_block_from_pcb()`) to extract validated sub-circuits from `.kicad_pcb` boards into reusable `.kicad_block` directories.
- **PR KiCad Headless E2E CI Smoke Test (`.github/workflows/ci.yml`):** Enabled the `e2e-kicad` headless KiCad workflow job on pull requests (with `timeout-minutes: 20`), exercising `doctor --setup`, `blocks list`, `components verify`, `smoke`, and an unmocked `build`.
- **Tiered Component Verification (`verification_tier`) & GitHub Pages Catalog (`schemas/component_db.py`, `component_verify.py`, `scripts/build_catalog_site.py`, `.github/workflows/pages.yml`):** Replaced binary `reviewed_by_human` on `ComponentDefinition` (and all 103 `data/components/` JSONs) with `verification_tier` (`ai_extracted`, `cross_verified`, `human_verified`, `hardware_verified`), automatically promoting parts to `cross_verified` (`green`) when KiCad symbol/footprint, `datasheet_sha256`, and verified citations pass with zero errors/technical warnings; and added a zero-backend static component search portal (`scripts/build_catalog_site.py` + `.github/workflows/pages.yml` deploying to GitHub Pages).

### Changed
- **Routing Module Structure (`engines/routing/`):** Renamed `engines/freerouting/` to `engines/routing/` and split `annealer.py` / `pipeline2.py` helpers into `engines/placer/constraints_check.py` and `pipeline2_helpers.py`.
- **License & CI Hardening (`LICENSE`, `LICENSE-HARDWARE.md`, `.github/workflows/`, `pyproject.toml`):** Standardized `LICENSE` to Apache-2.0 with hardware licensing in `LICENSE-HARDWARE.md`, pinned all GitHub Actions to commit SHAs, added `mypy` + wheel bundled-data checks to `release.yml`, and capped `requires-python = ">=3.13,<3.14"`.
- **Benchmark Documentation (`docs/prompt-examples.md`):** Synced 19-board benchmark metrics and 3D renders (`19/19` 0 DRC violations, `17/19` Verified, total unconnected reduced from `107` to `2`).

### Fixed
- **HDI BGA Pre-Fanout Geometry (`fanout.py`):** Used fabricator `min_annular_ring_mm` instead of hardcoded `+0.2 mm` for via diameter (`0.25 mm` vs `0.35 mm` on `jlcpcb-hdi`), exact circle-to-point pad clearance, 4-ball diagonal quadrant-center dog-bone probes, and fab-minimum neck-down stub width (`0.09 mm`) on fine-pitch BGAs (`bga-002`, `bga-003`, `rules-004`).
- **Pre-Flight `dfm-001` Threshold & Polygon Clearance (`anchor_check.py`):** Enforced declared `board.edge_clearance_mm` (floored at `0.05 mm`) for regular anchors while keeping relaxed clearance for `edge_flush` anchors and strictly internal `MP`/`MH` tabs, and replaced the `max(pw, ph)/2` polygon approximation with exact rotated-pad-to-polygon clearance.
- **Declared `constraints.near` / `constraints.side` Extraction (`pipeline2_helpers.py`, `pipeline2.py`, `emc_physics.py`):** Fixed silent drop when reading `comp.model_extra` instead of `comp.constraints` (recovering 665 `near` hints across benchmark boards) and honored explicit non-IC `near` targets.
- **DSN Clearance Guard & ERC Notice Separation (`dsn_patcher.py`, `sch_compiler.py`):** Added a `+0.002 mm` (2 µm) clearance rounding guard in `DsnPatcher` and separated benign KiCad 10 `lib_symbol_mismatch` notices in `ErcReport`.
- **LLM Repair Loop Pinouts & Resilience (`llm/repair.py`, `llm/client.py`):** Auto-detected catalog MPNs from the user prompt and prior attempt payloads to inject exact pinout tables via `build_netlist_context(selected_mpns=...)`, added pre-ERC component DB pin validation (`_validate_db_pins`), bounded HTTP retries, separate `OSError`/`TimeoutError` LLM request handling, atomic `netlist.json` writes after ERC passes, structured ERC feedback + `failure_summary`, and `logger.info` on `_sync_board_hints_to_constraints()`.
- **Datasheet Cache URL Invalidation (`component_lookup.py`):** Stored a `.url` sidecar alongside cached MPN PDFs in `fetch_datasheet_secure()` so requesting a different URL for the same MPN re-downloads instead of returning stale cached bytes.
- **KiCad 10 Compatibility in Block Extractor & Component Verification (`block_extractor.py`, `component_verify.py`, `datasheet_extract.py`, `component_db.py`):** Updated `extract_block_from_pcb()` to parse KiCad 10 multi-line `(footprint`/`(segment`/`(via` blocks and string `(net "...")` references; handled bracketed/comma-separated stacked symbol pins (e.g. `"[1,15,38,39]"`) and treated omitted `no_connect` pins as `info` in `component_verify.py`; added `utf-8-sig` JSON reads for Windows BOM safety; fixed 3 `mypy` typing errors and added TI 2-row merged header support in `datasheet_extract.py` (recovering all 9 `TPS54331DR` pins); guarded `load_component_db()` against stale user-cache entries silently downgrading richer builtin definitions; tightened Python `FastRouteRunner` watchdog timeouts in `pipeline2.py` (`attempt_max_time + 90` and `150s` for `max_time=60` reroutes); and passed `--router.fanout.enabled=false` explicitly in `FastRouteRunner.build_command()` when `fanout_enabled=False` so FastRoute 0.2.0's internal fanout stage does not loop against pre-fanout vias placed by `fanout.py`.
- **Catalog Datasheet Backfill (`data/components/`):** Backfilled 71/103 components with verified `datasheet_sha256` hashes, 62/103 with 944 verbatim pin `cite`s, and populated the 4 remaining 0-pin entries (`tja1051t-3-1j`, `nup2105lt1g`, `ldl1117s33r`, `esp32-s3-wroom-1`), reaching `0 RED` errors across all 103 parts with KiCad 10 libraries (`green=22, amber=81, red=0`).

### Security
- **SSRF IP Pinning, Redirect Validation & Bounded API Reads (`component_lookup.py`):** Eliminated DNS-rebinding TOCTOU in `fetch_datasheet_secure()` via `_PinnedHTTPSConnection` (direct dial to validated IP with original `Host`/SNI), re-validated every HTTP redirect hop, and capped `jlcsearch` API response reads (`DEFAULT_API_MAX_BYTES = 10 MiB`).
- **MCP Confinement Ergonomics (`mcp_server.py`, `scaffolder.py`):** Emitted an explicit `stderr` notice on `prompt2gerber mcp` startup when `PROMPT2GERBER_MCP_ROOT` is unset, and automatically pinned `env.PROMPT2GERBER_MCP_ROOT` to the workspace root in project-local MCP configs generated by `--init`.
- **FastRoute Runtime Precedence & Threat Model (`fastroute_manager.py`, `SECURITY.md`):** Preferred the SHA-256-verified cached `fastroute` binary over `PATH` (logging a warning on unverified `PATH` fallback) and documented the external component metadata / datasheet prompt-injection boundary in `SECURITY.md`.

## [0.2.5] - 2026-12-29

### Added
- **MCP Workspace Confinement (`mcp_server.py`):** Added `PROMPT2GERBER_MCP_ROOT` allow-list enforcement (single directory or `os.pathsep`-delimited roots) via `_resolve_mcp_workspace()` across `sch_build`, `pcb_build`, `build`, `pcb_check`, and `pcb_inspect` before any file write or subprocess execution.
- **Shared Local UI Security Module (`ui_security.py`):** Added `LocalUiServer`, per-session CSRF token (`X-P2G-Token` / `?token=`), `Host`/`Origin` validation, `Content-Type: application/json` enforcement, 2 MiB `Content-Length` cap, and `safe_json_for_script()`.
- **Security Documentation (`SECURITY.md`):** Documented the MCP server threat model (`PROMPT2GERBER_MCP_ROOT`), FastRoute binary supply-chain trust boundary (`parisxmas/fastroute`, pinned SHA-256 checksums, `PATH` precedence), and local web UI hardening.

### Fixed
- **Deterministic Schematic UUIDs (`sch_layout.py`):** Replaced all `uuid.uuid4()` calls with a collision-safe deterministic `uuid.uuid5` generator (`_SchUuidGen`) while preserving existing `.kicad_pro` `root_uuid`, making `.kicad_sch` output byte-for-byte reproducible across runs.
- **Packaged Custom Symbol Libraries (`pyproject.toml`, `component_db.py`, `sch_compiler.py`):** Included `data/symbols/` in wheel `force-include` and switched `sch_compiler.py` from `parents[3]` to `get_builtin_symbols_dir()`.
- **Local Web UI CSRF & XSS Hardening (`bringup_ui.py`, `pcb_ui.py`, `enclosure_ui.py`):** Enforced `validate_local_post()` on all `POST` endpoints, removed inline `onclick`/`onchange` handlers in `bringup_ui.py`, HTML-escaped project titles, escaped `ref`/`label` in `pcb_ui.py` SVG/BOM rendering, and escaped `<` in embedded script JSON.
- **Bring-Up Safety Gate, Geometry & IDs (`bringup_ui.py`, `bringup.py`):** Included `diff_pair` in `powerOffSafe()`, made `_split_top_level_footprints()` indentation-independent with empty-parse warning, replaced the 300-char pad window with balanced S-expression extraction, added general rotated pad AABBs, disambiguated `fn-led-*` / `fn-btn-*` step IDs with `[A-Za-z0-9_-]` sanitization, and preferred non-passive probe pins when no TP exists.
- **Pre-Flight Checker (`anchor_check.py`):** Reported invalid `constraints.json` as a `severity="error"` `rules-001` issue instead of silently returning `[]`, replaced the 300-char pad window with balanced S-expression extraction, and applied pad-local rotation with general rotated AABBs in `_transform_pad()`.
- **FastRoute Download Resilience (`fastroute_manager.py`):** Streamed archive downloads to disk in 64 KiB chunks (`shutil.copyfileobj`) with 3 retry attempts and backoff.
- **Guidelines (`review/guidelines.md`):** Aligned minimum Python version to `3.13+`.

## [0.2.4] - 2026-12-29

### Added
- **Interactive SVG Hardware Bring-Up Assistant (`prompt2gerber bringup ui`, `bringup.py`, `bringup_ui.py`, `cli/bringup.py`):** Structured `docs/bringup.json` output alongside `docs/bringup.md`, pure-Python `.kicad_pcb` geometry/pad parser, interactive Top/Bottom mirrored SVG viewer with zoom/pan, animated red (`+`) / cyan (`−`) probe markers, cross-side warning badge, Power-Off → Power-On safety banner, `PASS`/`FAIL`/`SKIP` + measured values persisted in `docs/bringup_results.json`.
- **Fast Pre-Flight Checker (`prompt2gerber pcb check`, `anchor_check.py`, `mcp_server.py`):** Pure-Python `< 100 ms` pre-flight validation covering `dfm-001` (exact inset on anchor pads incl. `SH`/`MP`), `dfm-002` (anchor/mounting-hole overlaps), `dfm-003` (`edge_flush` sanity), `if-006` (built-in footprint keepouts vs mounting holes/anchors via linear-time `O(n)` parser), `stackup-002` (area/pin density), `rules-001` (cross-references), and `bga-004` (fine-pitch `Default` and `POWER` track width). Exposed as MCP tool `pcb_check` and integrated into `sch build`.
- **OOB Metric Split (`annealer.py`, `pipeline2.py`, `cli/pcb.py`, `orchestrator.py`):** Separated `out_of_bounds` into `oob_free` (unanchored components, target `0`) and `oob_anchored` (intentional edge overhangs).
- **Prompt Examples Audit Script (`scripts/check_prompt_examples.py`):** Validates `docs/prompt-examples.md` metrics, ERC/DRC/OOB statuses, board dimensions, anchors, and 3D assets against `sandbox-agent/` (`--strict`, `--json`, `--copy-assets`).

### Fixed
- **Pipeline 2 Retry Ranking & Margin Backoff (`pipeline2.py`):** Ranked attempts by `(overlaps, unrouted, violations, oob_free, emc_tiebreak)` so `100% routed` candidates are never discarded for `oob_free=1`; backed off `routing_margin` and halved `extra_margins_mm` on `overlaps > 0`; propagated `neck_width_um` to post-DRC reroutes.
- **Cross-Side THT Collision Check (`annealer.py`):** Checked cross-side (`F.Cu` vs `B.Cu`) overlaps against actual through-hole drill pads instead of full component courtyards.
- **`B.Cu` Anchor Flip Consistency (`pcb_adapter.py`, `anchor_check.py`):** Applied `fp.Flip()` before `SetOrientationDegrees()` in `build_pcb_from_netlist()` and mirrored local Y for `bottom` anchors in pre-flight checks.
- **Adaptive FastRoute Timeout (`router.py`, `pipeline2.py`):** Added `layers` and `pads_count` complexity scaling to `compute_adaptive_max_time_sec()` (cap `1800 s` for `>= 6L` / `>= 100` nets / `>= 400` pads).
- **Pipeline 1 / Typing / Security:** Fixed `GroupValidationReport.warnings` crash in `pipeline1.py`, `mypy` typing in `anchor_check.py`/`migration_audit.py`, and replaced ReDoS-prone keepout regex with a linear-time parser (CodeQL #3/#4).

### Changed
- **Dependencies:** Upgraded `diskcache` `5.6.3 → 5.6.4` (`CVE-2025-69872`) and merged Dependabot updates (`skidl 3.1.0`, `softprops/action-gh-release 3`).
- **Docs & Templates:** Synced `docs/prompt-examples.md` (10-column table, neutral anchors, 19 `v0.2.3` from-scratch runs, 38 refreshed 3D renders), added `pcb check` / `edge_flush` / `if-007` guidance in `agent_instructions.md.tmpl`, and added `rf_nets_missing_no_neckdown` check in `migration_audit.py`.

## [0.2.3] - 2026-12-24

### Added
- **Dedicated Placer Modules (`src/prompt2gerber/engines/placer/`):** Split `annealer.py` into focused modules: `emc_targets.py` (EMC target extraction & penalty functions) and `post_passes.py` (deterministic `_snap_decoupling_caps()` post-annealing pass), keeping backwards-compatible re-exports in `annealer.py`.
- **HF vs. Bulk Decoupling Thresholds & Shared-Rail Pairing (`power-001`):** Added `max_bulk_cap_dist_mm: 10.0` to `data/knowledge/rules/design-rules.json` and `data/knowledge/power/README.md`, shared `is_bulk_capacitor()` helper in `emc_physics.py`, `component_values` wiring from `pipeline2.py`, and round-robin per-IC decoupling pairing (HF-first) on shared rails without `near` hints in `emc_targets.py`.
- **Post-Routing EMC Diagnostics & Filtering (`emc_physics.py`, `pipeline2.py`):** Added `component_near` support, `euclid_dist_mm`/`detour_ratio`/`cap_type`/`limit_mm` reporting in `decoupling_over_limit`, and shared `is_non_decoupling_cap_ref()` / `is_decoupling_ic_candidate()` filters (excluding `D*`, `Q*`, `J*`, `SW*`, `K*`, `TP*`, `Y*`, `ESD`, `TVS` and RC/reset/enable/soft-start/oscillator caps).
- **Direct Decoupling & Adjacent GND Pre-Fanout Stubs (`fanout.py`):** Added direct short `C_pad <-> IC_pad` stubs (widened up to `5.0 mm` when clear) to prevent FastRoute detours, and direct short bridges (`<= 1.2 mm`) between adjacent same-net SMD `GND`/plane pads on the same component.
- **Proactive Conflict, Escape & Satellite Safeguards (`annealer.py`, `emc_targets.py`, `pipeline2.py`, `migration_audit.py`):**
  - Anchored copper-pad clearance check against `Edge.Cuts` in `find_fixed_constraint_conflicts()` (`dfm-001`), catching `edge_flush` tabs touching/crossing the board edge (`< 0.05 mm`).
  - Large-IC (`>= 32` pads) edge escape margin (`bga-004`, `escape_edge_margin_mm: 1.2`) in `_compute_box_and_oob()`.
  - Automatic `rigid_groups` (`max_span = 5.0 mm`) for 2-pin satellite passives (`R_PROGN`, `R_FT_RREF`, `C_TX_P/N`, etc.) connected via a 2-pin non-plane net to a single IC (`>= 16` pads).
  - Adaptive `route_passes` (`>= 24` on complex boards) and near-complete (`1–2` unrouted, `0` violations) global `routing_margin` widening in `pipeline2.py`.
  - Agent template guidance (`agent_instructions.md.tmpl`) and `migration_audit.py` info check (`satellite_passives_missing_near`).

### Fixed
- **Asymmetric `B.Cu` Courtyard Mirroring (`annealer.py`):** `_component_box_offsets()` now accepts `layer` and mirrors local `Y` (`by0, by1 = -by1, -by0`) when a footprint is flipped between `F.Cu` and `B.Cu`, eliminating the `LoRaNode` `J_PROTO` ↔ `U1` short (`FAIL 6/0 → PASS 0/0`).
- **Tests (`test_fabricators.py`):** Updated `test_sync_kicad_pro_design_rules` to assert the managed `.kicad_dru` edge rule and calibrated `.kicad_pro` `min_copper_edge_clearance`.

### Verification
- Full unit suite: **160 passed** (`ruff` + `mypy` clean).
- 19-board benchmark suite (`sandbox-agent/`): **16/19 PASS (`0` DRC violations, `0` unconnected)** — including `BgaRfBenchmark`, `LoRaNode` (`1.90 mm`), `OpenHVAC` (`193.6 s`), `RP2040Board` (`max_decoupling 35.35 → 10.76 mm`), `MotorDriver` (`52.91 → 18.31 mm`), `IndustrialEth` (`50.47 → 25.94 mm`), `BleChipAnt`, `DoubleSidedNode`, `MultiGroundIso`. Remaining 3: `Retro6502-HDMI` (caught in 13 s by `dfm-001` on `J_SD` pad `SH`), `LoRaRfDiscrete` (`0/1` `RF_RFO_RAW`), `LogicAnalyzer16` (`0/17`).

## [0.2.2] - 2026-12-24

### Added
- **Targeted Benchmark Specs & Verification (`docs/prompt-examples.md`):** Added `D6` (`BleChipAnt`, 4L compact 2.4 GHz chip-antenna beacon), `D7` (`DoubleSidedNode`, 4L `25×20 mm` `--double-sided`), and `D8` (`MultiGroundIso`, 4L multi-domain `GND`/`AGND`/`GND_ISO`/`PE` + `MCP6004`) to the unified progression (19 levels total). All 3 passed ERC and DRC (`0/0` violations/unconnected).
- **Managed `.kicad_dru` Board-Edge Clearance Rule (`pcb_adapter.py`):** `_sync_kicad_dru_edge_rule()` keeps strict `edge_clearance_mm` on `Edge.Cuts` in `<project>.kicad_dru` (delimited by `# BEGIN/#END prompt2gerber_edge_clearance` markers) while calibrating `.kicad_pro`'s `min_copper_edge_clearance` to `min_hole_clearance` so internal connector NPTH locating pegs (e.g., `USB_C_Receptacle_Amphenol_12401548E4-2A`) no longer trigger false `copper_edge_clearance` errors (`LogicAnalyzer16` DRC violations: `9 → 0`).

### Fixed
- **Isolated Ground `PWR_FLAG` & Sub-Sheet Global Labels (`sch_layout.py`, `sch_compiler.py`):** Extracted shared `is_ground_net_name()` (including `GND_ISO`, `AGND`, `GND[0-9]+`) and emitted `global_label` for non-bus `power_net_names` on sub-sheets so isolated grounds connect cleanly to their root `PWR_FLAG` (`IndustrialCtrl` ERC: `1 → 0`, **19/19 ERC PASS**).
- **Pre-Fanout Stub Collision Avoidance (`fanout.py`):** Added `_seg_to_seg_dist()` and updated `_stub_is_clear()` to check `existing_vias`, `npth_obstacles`, and previously placed `stubs` from other nets (`BgaRfBenchmark` DRC violations: `2 → 0`, `GND ↔ VCC_3V3` short eliminated).
- **Post-Placement Footprint Keepout Refresh (`pipeline2.py`):** Re-extract `placed_snapshot` via `extract_board_geometry(pcb_file)` after `apply_placement()` when `snapshot.keepout_rects` is non-empty so `fanout.py` respects moved footprint rule areas (`DoubleSidedNode` `SHT40` `U3` keepout DRC: `1 → 0`).
- **RF Termination Detection (`annealer.py`):** Recognized `ANT*` and `AE*` reference prefixes alongside `J*` in `if-007` RF chain extraction.
- **Silkscreen Crowding (`pcb_adapter.py`):** Expanded `polish_board_dfm()` candidate rings up to `4.2×` in 8 directions with a body-relaxed fallback pass (verified on `Bms3S`: `34` moved, `OBD2Scanner`: `46` moved).
- **EMC Logging Key & SKiDL Env Vars (`cli/pcb.py`, `pipeline2.py`, `sch_compiler.py`):** Fixed `max_decoupling_dist_mm` key lookup for `[EMC]` logging (with `max_decoupling_mm` fallback) and added `KICAD7`/`KICAD6` to `_configure_skidl_env()`.

### Changed
- **CI macOS Runner Schedule (`.github/workflows/ci.yml`):** Moved `macos-latest` into a dedicated `test-macos` job triggered on `schedule` and `workflow_dispatch`, keeping `ubuntu-latest` + `windows-latest` on every push and PR.

## [0.2.1] - 2026-12-24

### Added
- **Discrete RF Ordered Chain Rule & Placement (`data/knowledge/`, `annealer.py`):** Added KB rule `if-007` (Discrete RF 50 Ω Signal-Chain Inline Layout) to `interfaces-esd/README.md`, `sources.md`, and `design-rules.json`, and implemented bounded BFS RF chain extraction (`RF IC → RF switch/balun → pi-network → SMA/U.FL`) with `in_line_path_metrics()` detour/order penalties and `max_segment_mm` checks in both `_evaluate()` and `_IncrementalEvaluator` (zero cost on non-RF boards).
- **Pad-to-Pad HF Decoupling (`annealer.py`, `design-rules.json`):** Pre-indexed rail pad numbers (`decoupling_pads`) for decoupling capacitor pairs to measure exact pad-to-pad distance instead of component-origin distance, with a gentle `inner_pull_weight` (`power-001`) inside `max_trace_to_cap_mm`.
- **Enclosure `top_cutouts`, Component Assets & Benchmarks (`enclosure.py`, `data/`, `docs/`):** Added display-window `top_cutouts` support; promoted `sn74lvc1t45dbvr.json`, `bq7692003pw.json`, `ESSOP-10-1EP_3.9x4.9mm_P1mm.kicad_mod`, `SAE_J1962M_16Pin_RA`, `ESP32-C6-MINI-1`, and `Local.pretty` footprints; updated `csfBGA285_10x10mm_P0.5mm.kicad_mod` and `Custom_MixedSignal.kicad_sym`; fixed `tja1051t-3-1j.json` symbol name (`TJA1051T_3` → `TJA1051T-3`).
- **GitHub Issue Templates (`.github/ISSUE_TEMPLATE/`):** Added `feature_request.yml`, `component_request.yml`, and `config.yml` (targeting `master` docs and private security advisories).

### Fixed
- **Multi-Unit Schematic Symbol Placement (`sch_layout.py`):** Added `_extract_pin_positions_by_unit()` to parse `<name>_<unit>_<style>` sub-symbols (including `extends` inheritance) and emit one `(symbol ... (unit U))` instance per unit so multi-unit parts (`TLP291-4`, `MCP6004`) no longer overlay pins on unit `A` (verified with `kicad-cli sch erc`: 0 errors on synthetic test and `IndustrialCtrl` `/Di Opto/` & `/Analog In/` sheets).
- **Pipeline, Placer, Fanout & Schematic Fixes (`pipeline2.py`, `annealer.py`, `fanout.py`, `sch_compiler.py`, `cli/pcb.py`):** Removed premature `break` on `blocked` diagnosis so remaining retry attempts run; rolled back `add_island_bridges()` when introducing new DRC violations; checked `constraints.keepout_zones` only in `find_fixed_constraint_conflicts()`; auto-emitted `PWR_FLAG` for isolated ground nets; widened fanout via `edge_margin` to `edge_clearance_mm + via_radius + 0.1` and mounting-hole exclusion margin to `0.75 mm`; fixed `[EMC]` logging fallback; added `permissions: contents: read` in `.github/workflows/ci.yml` to resolve CodeQL workflow alerts and installed `kicad-symbols`/`kicad-footprints` in the `e2e-kicad` CI job.

### Verification
- Full 16-board regression across `sandbox-agent/`: **15/16 ERC PASS** (only `IndustrialCtrl` has 1 remaining `U_RS485` pin 11 `GND2` `power_pin_not_driven` error), **12/16 PCB PASS** (0 unrouted, 0 DRC violations).

### Dependencies
- Bumped `platformdirs` to `4.16.0`, `typer` to `0.29.5`, `mypy` to `2.5.0`, and `ruff` to `0.17.8` via Dependabot.

## [0.2.0] - 2026-12-19

### Added
- **Parametric 3D Enclosure Generator & Interactive 3D Fit Viewer (`engines/enclosure.py`, `enclosure_ui.py`, `cli/enclosure.py`, `cli/pcb.py`):** Added `prompt2gerber enclosure build` (and `pcb build --enclosure`) emitting manufacturer-ready `enclosure_bottom.stl` / `enclosure_top.stl`, editable `enclosure.scad`, and `pcb_preview.glb` (via `kicad-cli pcb export glb`) with corner mounting standoffs and `edge_flush` connector cutouts. Added `prompt2gerber enclosure ui` Three.js viewer with **Compact ↔ Exploded** toggle, shell opacity slider, camera presets, and automatic server shutdown when the browser tab closes.
- **Family-Organized Component DB & 500-Part Catalog Index (`data/components/`, `component_db.py`, `cli/kicad_tools.py`, `mcp_server.py`, `.agents/skills/component-catalog/`):** Organized `data/components/` into 10 family folders with `catalog.json` powering single-read `search` / `kicad_search` (surfacing `Verified`, `IA Extracted`, and `To Do` entries) and auto-generated `data/components/README.md`. Expanded extracted parts to **101** (`28 Verified`, `73 IA Extracted`) and added 4 custom footprints (`ESP32-S3-MINI-1`, `ESP32-C3-MINI-1`, `Bosch_LGA-10_2x2mm_P0.5mm`, `ROHM_WSOF6_1.6x3.0mm_P0.5mm`).
- **Multi-Part VRML 2.0 Fallback 3D Models & `ESP32-S3-WROOM-1` Override (`pcb_adapter.py`, `data/footprints/`):** Upgraded `_ensure_fallback_3d_model` (`# p2g-vrml-v2`) with recognizable multi-shape models (`J1962/OBD`, 3.5 mm audio jack, USB-C, RJ45, tactile switch, inductors, connectors, ICs). Added `data/footprints/RF_Module.pretty/ESP32-S3-WROOM-1.kicad_mod` with tight `19.5 × 26.7 mm` courtyard and JLCPCB-compliant `0.30 mm` EPAD thermal-via drills.
- **Level 7-2 `OBD2Scanner` Benchmark Example (`docs/prompt-examples.md`, `docs/assets/`):** Split Level 7 into `7-1` (`UsbAudio`) and `7-2` (`OBD2Scanner`, 4-layer automotive ESP32-S3 with right-angle SAE J1962M 16-pin connector) with observed metrics and 3D renders.

### Changed
- **Documentation & Workspace Layout (`bringup.py`, `orchestrator.py`, `agent_instructions.md.tmpl`, `migration_audit.py`, `TODO.md`):** Moved `bringup.md` to `docs/bringup.md`; enforced root `README.md` maintenance and optional post-3D-review enclosure offer in `agent_instructions.md.tmpl`; added `missing_project_readme` and `inner_only_net_class_layers` checks in `migration_audit.py`; reorganized `TODO.md` into `Bugs to Fix`, `New Features`, and `Backlog`.
- **Component Pinouts (`data/components/`):** Completed all 144 pins in `lfe5u-25f-6tn144c.json` (from Lattice `FPGA-SC-02033` v2.0) and added the 8 datasheet pins to `tps54331dr.json` for KiCad 10 fallback symbol generation.

### Fixed
- **Placer & KiCad Rotation Consistency (`geometry.py`, `pcb_adapter.py`, `annealer.py`):** Replaced doubled symmetric courtyard extents with unrotated asymmetric `courtyard_bounds_mm`; aligned `rotate_vector` and `pcb_adapter.py` with KiCad's Y-down CCW rotation convention (fixing `JP1`/`JP2` `overlaps=0` vs DRC `courtyards_overlap`); strengthened `rigid_groups` cohesion with cluster-local jumps; honored `netlist.components[ref].constraints.near` hints during decoupling grouping.
- **DRC, FastRoute, Stitching & Local Libs (`pcb_adapter.py`, `pipeline2.py`, `dsn_patcher.py`, `stitcher.py`, `sch_compiler.py`, `indexer.py`, `cli/pcb.py`):** Synced `min_hole_clearance`/`min_hole_to_hole` from `FabricatorProfile`; auto-stripped `_ThermalVias` and clamped sub-minimum EPAD thermal-via drills; auto-prepended `F.Cu` for inner-only `net_classes`; scaled `stitcher.py` clearances from `net_classes`; hardened post-DRC stitcher/reroute against isolated `GND` vias and `unconnected-(...)` pseudo-nets; removed `runtime_dir=ws` from `reroute_runner` to reuse the centralized FastRoute cache; added project-local `sym-lib-table`/`fp-lib-table` generation, `libs/symbols/` lookup in `pins`, and flat `.kicad_mod` loading; emitted `fab/reports/build_report.md` and `docs/bringup.md` on `pcb build` even when DRC fails.

## [0.1.15] - 2026-12-19

### Added
- **Component DB & Builtin Footprint Library (`data/components/`, `data/footprints/`, `component_db.py`, `pcb_adapter.py`):** Promoted 14 human-reviewed components from `sandbox/` (`28` total) and 7 custom/patched `.kicad_mod` footprints (including `USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal` with `>= 0.325 mm` NPTH hole clearance); wired `get_builtin_footprints_dir()` with `local > data/footprints > KiCad` precedence.
- **Unanchored `side_overrides` & DB `.kicad_sym` Fallback (`constraints.py`, `pipeline2.py`, `annealer.py`, `sch_compiler.py`):** Added `side_overrides` (supporting `top`/`bottom`/`F.Cu`/`B.Cu` without locking XY coordinates) and automatic local `.kicad_sym` generation from `data/components/` when stock KiCad libraries lack a cataloged symbol.

### Changed
- **EMC Decoupling Weight & Read-Only 3D Review (`annealer.py`, `pcb_3d_review_skill.md.tmpl`, `agent_instructions.md.tmpl`):** Strengthened decoupling-capacitor proximity penalty in both `_evaluate` and `_IncrementalEvaluator`; made `pcb-3d-review` strictly read-only with explicit 3-option user sign-off; updated `docs/prompt-examples.md` and `docs/assets/` with benchmark PC specs, run times, 3D renders, and observed findings across Levels 1–10.

### Fixed
- **`.kicad_pro` `Default` Netclass Sync & Empty Courtyards (`pcb_adapter.py`, `annealer.py`):** Initialized `net_settings.classes[0]` (`Default`) when absent so `jlcpcb`/`jlcpcb-hdi` clearances are enforced by KiCad DRC; guarded `GetCourtyard()` against empty `BBox()` on `MH*` mounting holes and excluded synthetic `MH*` from self-overlap; fixed `_3DMODELS_DIR` and `F.Fab`-based `.wrl` 3D proxy centering.
- **Schematic, DFM & Schema Fixes (`sch_layout.py`, `pcb_adapter.py`, `group_rules.py`, `constraints.py`):** Eliminated horizontal signal stub crossings on top/bottom pins (`PHY_VDDCR`), added silkscreen text-vs-text and text-vs-edge avoidance in `polish_board_dfm`, allowed negative `power_rails` (`nominal_v != 0`), tokenized `i2c_pullup` (`QSPI_SCLK`), normalized `AnchorPlacement.side` (`F.Cu`/`B.Cu`), and removed `_ThermalVias` from JLCPCB-targeted DB components.

## [0.1.14] - 2026-12-18

### Added
- **Multi-Angle 3D PCB Rendering & `pcb-3d-review` Skill (`pcb_adapter.py`, `cli/pcb.py`, `scaffolder.py`):** Added `render_3d_views()` generating `render_top.png`, `render_bottom.png`, `render_iso_front.png`, and `render_iso_back.png` via `kicad-cli pcb render` (best-effort), exposed `prompt2gerber pcb render`, and installed the mandatory `pcb-3d-review` skill + `migration_audit.py` check.
- **Turnkey PCB Region & DRC Inspector (`pcb_inspect.py`, `cli/pcb.py`, `mcp_server.py`):** Added `prompt2gerber pcb inspect` (`--ref`, `--x`/`--y`, `--radius`, `--drc`) and the `pcb_inspect` MCP tool so agents inspect local pads/vias/tracks and DRC findings without ad-hoc `pcbnew` scripts.
- **Incremental Session Seeding (`pipeline2.py`, `cli/pcb.py`):** Exposed `--initial-session` on `pcb build` / `run_pipeline2()` and automatically reused `.retry_seed.ses` when a retry keeps identical component placements.
- **JLCPCB 6L+ HDI Profile (`fabricators.py`, `design-rules.json`):** Added `jlcpcb-hdi` (`0.09 mm` min track/clearance, `0.15 mm` drill / `0.25 mm` via) for 0.4 mm pitch BGA benchmarks.

### Changed
- **Documentation & Agent Instructions (`docs/prompt-examples.md`, `README.md`, `agent_instructions.md.tmpl`):** Marked Level 6 (`LoRaNode`) and Level 7 (`UsbAudio`) as **Verified** and Level 10 (`BgaRfBenchmark`) as **Benchmark (Observed)**; removed ASCII layout prompt instructions in favor of `prompt2gerber pcb ui .`; forbade ad-hoc `pcbnew` scripts in favor of `pcb inspect`; pruned deferred items from `TODO.md`.

### Fixed
- **Automatic NPTH Mounting Holes (`pcb_adapter.py`):** `_PCBNEW_BUILD_SCRIPT` now drills locked NPTH footprints (`MH1..MHn`, excluded from BOM/CPL) for every entry in `constraints.board.mounting_holes` (skipping coordinates already occupied by explicit `MountingHole` components).

## [0.1.13] - 2026-12-16

### Added
- **Parallel Multi-Seed Placement Portfolio (`annealer.py`, `pipeline2.py`):** Added `place_board_portfolio()` running 2–4 seeds in parallel and selecting the best `(overlaps, oob, cost, hpwl)` candidate.
- **Exact Polyline EMC Metrology & IPC-2221 Sizing (`emc_physics.py`, `pipeline2.py`, `stitcher.py`):** Upgraded `compute_post_routing_emc_metrics()` to use exact `routed_tracks` / `dsn_metrics` lengths and via counts; added `si-005` return vias, explicit `high_speed_nets`, and IPC-2221 `power_rails` trace width auto-sizing.
- **Domain Partitioning, Bus-Crossing & DFM Polish (`annealer.py`, `pcb_adapter.py`, `router.py`):** Wired `manifest.rigid_groups`, functional-block domain separation, bus/diff-pair crossing penalties, KiCad teardrops and silkscreen-vs-pad/via collision cleanup (`polish_board_dfm`), and post-DRC rerouting.
- **Pad-to-Pad Weighted HPWL & Incremental $\Delta$-Cost Annealing (`annealer.py`):** Added pad-to-pad weighted HPWL and exact incremental delta-cost evaluation for faster annealing on large boards.

### Changed
- **Python `>=3.13` & Simplified CI (`.github/workflows/ci.yml`, `pyproject.toml`):** Standardized `requires-python = ">=3.13"`, `ruff`, and `mypy` on Python `3.13`; added CI `concurrency` cancellation, reduced the test matrix to 3 OS runners on `3.13`, and updated `e2e-kicad` actions to `@v7`.

### Fixed
- **DRC, Fanout, EMC & Test Robustness:** Synced `.kicad_pro` Default netclass, accepted `rotation_deg` alias, fixed nearest-IC decoupling, removed obsolete OBD2 schema fields, and mocked `polish_board_dfm` in `pipeline2` rollback unit tests.

## [0.1.12] - 2026-12-16

### Added
- **FastRoute `v0.2.0` with Pinned SHA-256 & Safe Extraction (`fastroute_manager.py`):** Upgraded default FastRoute binary to `v0.2.0` (3-6% faster routing, T-joint connectivity fix), replaced `urlretrieve` with `urlopen(..., timeout=60)`, enforced pinned SHA-256 verification per OS/arch, and added `tarfile(..., filter="data")` + zip path-traversal guards.
- **EMC Placement & Post-Routing Metrology (`annealer.py`, `emc_physics.py`, `pipeline2.py`, `orchestrator.py`):** Wired `decoupling_effective_inductance_nh` (`power-001` / `power-003`), inductor `magnetic_field_coupling`, and `constraints.separation_rules` (`electric_field_coupling`) into simulated annealing; added `compute_post_routing_emc_metrics()` reporting decoupling ESL, ESD in-line order, and SMPS loop inductance to `build_report.json`, `build_report.md`, and console hints; documented `separation_rules` aggressor/victim guidance in `agent_instructions.md.tmpl`.
- **Shared KiCad S-Expression Module (`kicad/sexp.py`) & `doctor` `pcbnew` Check:** Extracted `find_balanced_block` / `extract_symbol_block` into `kicad/sexp.py`, added `_check_kicad_python()` (`pcbnew` import check) to `run_doctor()`, and added explicit `encoding="utf-8", errors="replace"` to KiCad `subprocess.run` calls.
- **MCP Observability & Release/CI E2E Gates:** Added `layout_retries` / `max_time_sec` to `MCP_TOOLS` schemas and `append_build_history()` to MCP build tools; added `src/prompt2gerber/__init__.py` `__version__` verification to `.github/workflows/release.yml` and a scheduled/manual `e2e-kicad` Linux CI job in `.github/workflows/ci.yml`.

### Fixed
- **Pipeline 2 Retry Rollback Guard (`pipeline2.py`):** Replaced inverted `best_rank[0] != 0` guard with `best_attempt != last_applied_attempt` so a worse retry never corrupts the final PCB/SES.
- **Strict Pad Assignment (`pcb_adapter.py`):** `_PCBNEW_BUILD_SCRIPT` now raises `ValueError` with available pad numbers when a `netlist.json` component or pin is missing instead of silently dropping connections.
- **Copper Plane Net Order & 6+ Layer Gerbers (`pcb_adapter.py`):** `_PCBNEW_SES_IMPORT_SCRIPT` uses `plane_nets[0]` (matching `stitcher.py`) instead of `sorted(plane_nets)[0]`, pours `plane_nets[1]` on `In2.Cu` on 4+ layer boards, and `export_gerbers_and_previews()` dynamically exports all inner copper layers (`In1.Cu..In(N-2).Cu`).
- **FastRoute Timeout & Stale Artifacts (`router.py`):** Unlinks stale `.ses`/`.fastroute.json` files before each run and enforces `timeout_sec` via `threading.Timer` even if stdout stalls.
- **`pcb_ui.py` Schema & Escaping:** Resolves `manifest.json` package dimensions via `manifest.components[ref].package` (`width_mm`/`length_mm`), emits `diameter_mm` on mounting holes (honored by `annealer.py`/`stitcher.py`), and escapes HTML/script interpolations.
- **Code & Doc Cleanup:** Removed dead `_write_label_schematic_fallback` and unused `import csv` in embedded scripts, updated legacy `FreeRouting` references to `FastRoute`, and synchronized `review/guidelines.md`, `README.md`, and `TODO.md`.

## [0.1.11] - 2026-12-14

### Added
- **Adaptive FastRoute Routing Effort (`pipeline2.py`, `cli/common.py`):** Automatically scales `multi_start` (`1` on simple boards, `2` on complex/fine-pitch/SI boards on attempt 1, escalating to `4` on retries) and caps attempt 1 wall-clock time (`180 s` / `240 s`) before falling back to full `compute_adaptive_max_time_sec()` on retries, with no extra CLI options.
- **Full-Build Timing Breakdown (`orchestrator.py`, `cli/__init__.py`):** Records `pipeline1_sec` (schematic + ERC) and `stage_timings_sec` in `FullBuildResult`, `fab/reports/build_report.json`, `fab/reports/build_report.md`, and `prompt2gerber build` history logs.
- **Initialized Workspace Guard (`require_initialized_workspace`):** Validates `netlist.json` / `constraints.json` across `build`, `sch build`, `pcb build`, and `pcb ui`, suggesting initialized subdirectories when invoked from a parent folder.
- **Progressive Prompt Examples (`docs/prompt-examples.md`):** Reorganized into a 10-level difficulty ladder including verified builds for `LedBreakout`, `ClimaStick`, `MotorDriver`, `RP2040Board`, `OpenHVAC`, and `Retro6502-HDMI`.

### Fixed
- **Interactive PCB UI Reliability (`pcb_ui.py`):** Starts the HTTP server thread before opening the browser, prints the listening URL, fixes Windows `Ctrl+C` interruption via `done_event.wait(timeout=0.5)`, handles `/favicon.ico` with `204`, and returns an HTTP 500 error page instead of closing connections empty on errors.

## [0.1.10] - 2026-12-13

### Added
- **Routing Time Cap (`--max-time`), Dominant-Block Early Stop, Neck-Down Fallback & 4L GND Skip:** Added `--max-time` CLI option (adaptive `300-900 s` default via `compute_adaptive_max_time_sec()`, `0` for unlimited), conditional `--router.autorouter.ignore_net_classes` for `GND` on 4+ layer boards (`resolve_ignored_gnd_dsn_classes()`), early retry stop when `diag.blocked_count > diag.congestion_count`, bounded `--router.neck_width_um` fallback on congestion retries, and `fine_pitch_rule_too_wide` / `layer_count_vs_package_density` checks in `migration_audit.py` + `agent_instructions.md.tmpl`.
- **Pre-Fanout Diagonal Search & Safe 4L `GND` Skip Guard:** Added diagonal + `0.85 mm` escape steps in `compute_pre_fanout()` and guarded `--router.autorouter.ignore_net_classes` on `fanout_plan.skipped_pads == 0` so FastRoute keeps `GND` active whenever any SMD `GND` pad could not be pre-fanned out.
- **Minimalist 3D VRML Fallback (`pcb_adapter.py`):** Automatically generates minimalist `.wrl` 3D proxy bodies under `libs/footprints/3dmodels/` during PCB build whenever a footprint lacks an existing `.step`/`.wrl` model on disk, so component selection is never constrained by 3D model availability.
- **Interactive Macro PCB Layout UI (`prompt2gerber pcb ui`):** Added `pcb_ui.py` and `prompt2gerber pcb ui` serving a zero-dependency local web/SVG editor to visually inspect and drag/rotate/snap board dimensions, mounting holes, and anchored edge connectors (with mating-direction arrows and fix/unfix controls) into `constraints.json` before routing.
- **Curated & Machine-Readable PCB Knowledge Base (`data/knowledge/`, `prompt2gerber kb`, MCP):** Created `data/knowledge/` with 8 thematic modules (`rules`, `stackup`, `bga-fanout`, `power`, `si-emc`, `dfm-assembly`, `interfaces-esd`, `calibration`), `design-rules.json`, `sources.md`, wheel packaging, `prompt2gerber kb` (`list`, `show`, `search`), `kb_search`/`kb_show` MCP tools, and `rule_id` / threshold traceability across `migration_audit.py`, `group_rules.py`, `fabricators.py`, `fanout.py`, `stitcher.py`, `annealer.py`, `buck_compensation.py`, and `pipeline2.py`.
- **Per-Stage Pipeline 2 Profiling (`stage_timings_sec`):** Added `Pipeline2Result.stage_timings_sec` (per-attempt and per-stage timings) persisted to `fab/reports/build_history.jsonl` and printed to console.
- **Seeded Retro6502 Component Definitions (`data/components/`):** Added 8 human-reviewed component JSONs (`AMS1117-3.3`, `AP2112K-2.5`, `AS6C4008-55TIN`, `LFE5U-25F-6TN144C`, `RP2040`, `TLV62569DBVR`, `W25Q128JVS`, `W65C02S6TQG-14`) and updated `docs/prompt-examples.md` with verified `Retro6502-HDMI` 0-DRC / 0-unconnected results and 3D top/bottom renders.
- **Windows PowerShell 5.1 Safety Guidance (`datasheet_extract_skill.md.tmpl`):** Added guidance to avoid bare `Invoke-WebRequest` without `-UseBasicParsing` in headless Windows shells.

### Fixed
- **DSN Patcher Track Width Floor:** Removed the hardcoded `0.20 mm` minimum clamp in `DsnPatcher` so fine `net_classes` (`0.15 mm` / `0.127 mm` for JLCPCB) are preserved down to the active fabricator profile's `min_track_width_mm`.
- **Migration Audit `components` Dict Handling:** Fixed `audit_workspace_migration()` to normalize dict-shaped `netlist.json -> components` (standard `Netlist` schema) instead of iterating over string keys.

## [0.1.9] - 2026-12-11

### Added
- **Deterministic Pre-Fanout (`fanout.py`):** Added `compute_pre_fanout()`, `snapshot_with_placement()`, and `apply_pre_fanout()` in `pcb_adapter.py` / `pipeline2.py` to inject short locked copper stubs and through-hole vias (plus via-in-pad on large thermal pads) for SMD `plane_nets` pads before Specctra DSN export.
- **Richer Specctra DSN Rule Patching (`dsn_patcher.py`):** Added per-`net_class` via padstack injection (`via_diameter_mm`, `via_drill_mm` -> `(use_via ...)` + `(padstack ...)`) and layer restrictions (`layers` / `allowed_layers` -> `(use_layer ...)`).
- **Workspace Version Marker, Changelog & Migration Audit (`--update`):** Added `.prompt2gerber-version` tracking in `--init` / `--update`, packaged `CHANGELOG.md`, and added `migration_audit.py` to print relevant changelog sections before an actionable workspace audit (`missing_fabricator_profile`, `missing_differential_pairs`, `missing_test_points`, 4+ layer `net_classes` hints) in `--update` and `[Hint]` diagnostics in `pcb build`.

### Fixed
- **KiCad 10 Track/Via Deletion & JSON Parsing:** Replaced `board.Remove()` with `board.Delete()` in `_PCBNEW_PRE_FANOUT_SCRIPT` and `_PCBNEW_REPAIR_DRC_SCRIPT` to avoid SWIG memory-leak stdout noise, and hardened `_run_kicad_python()` JSON line parsing.

### Changed
- **Removed `--thorough` / `--fast` CLI Flags; Thorough Settings Now Default:** Promoted `4000` placement iterations, `20` FastRoute passes, `3` retries, and `multi_start=4` to the default build configuration in `resolve_build_preset()` and `run_pipeline2()`, and removed `--thorough` and `--fast` from `pcb build`, `build`, and `generate`.

## [0.1.8] - 2026-12-11

### Added
- **Double-Sided Passive Fallback (`--double-sided`):** Added `allow_bottom_passives` in `annealer.py` and `pipeline2.py` (preferring `F.Cu` by default with a `B.Cu` cost penalty), `--double-sided` CLI option on `pcb build`, `build`, and `generate`, and an interactive `typer.confirm()` fallback prompt when single-sided placement fails.
- **Automatic Post-DRC Repair Loop:** Added `parse_drc_repair_targets()` and `repair_drc_violations()` in `pcb_adapter.py` (integrated into `pipeline2.py`) to remove conflicting stitching vias and switch starved internal plane zones (`In1.Cu`/`In2.Cu`) to `ZONE_CONNECTION_FULL`, then re-run KiCad DRC automatically.
- **FastRoute Fanout, Stackup Layer Heights & Parallel Optimizer:** Added `fanout_enabled` (`--router.fanout.enabled=true` when components with $\ge 16$ pads are present), `optimizer_mode="parallel"` (`--optimizer-mode=parallel`), and `resolve_layer_heights_mm()` (`--layer-heights` on 4+ layer boards) in `fabricators.py`, `router.py`, and `pipeline2.py`.
- **FastRoute `--diagnose` Feedback Loop:** Added `DiagnoseSummary` and `parse_fastroute_diagnosis()` in `router.py` (reading FastRoute's `"diagnosis"` and `"unrouted"` report fields), targeted `extra_margins_mm` per component in `annealer.py`, and congestion-targeted retries / early stop on geometry-blocked connections in `pipeline2.py`.

### Fixed
- **Fixed Anchor Courtyard Gap & Margin Inflation:** Aligned `find_fixed_constraint_conflicts()` in `annealer.py` with the `0.15 mm` minimum courtyard gap enforced by `_evaluate()`, and prevented `place_board()` from inflating fixed anchors with `routing_margin_mm`.

### Changed
- **Default 45° Trace Chamfering & 3 Layout Retries:** Enabled `max_bend_angle=45` (`--router.max_bend_angle=45`) and `layout_retries=3` by default in `cli/common.py`, `pipeline2.py`, and `orchestrator.py` (keeping `--fast` unchamfered for speed).
- **Copilot Local MCP Config:** Migrated `copilot` project-local MCP config in `scaffolder.py` from `.vscode/mcp.json` (`servers`) to `.github/mcp.json` (`mcpServers`).
- **On-Demand Review Skill:** Moved the `review` skill reference in `agent_instructions.md.tmpl` out of the mandatory `sch build` / `pcb build` steps into an on-demand audit section.
- **Documentation Cleanup:** Consolidated implemented features into `README.md`, pruned completed items from `TODO.md`, updated `pyproject.toml` metadata, and removed `ROADMAP.md`.

## [0.1.7] - 2026-12-07

### Added
- **Non-Destructive Workspace Updater (`--update`):** Added `prompt2gerber --update <dir> [--agent ...]` (with automatic agent detection) to refresh agent instructions, skills (`datasheet-extract`, `review`), and local MCP config without overwriting `netlist.json`, `constraints.json`, `manifest.json`, `*.kicad_pro`, or customized `docs/review/guidelines.md`.
- **Hierarchical Block-Per-Page Schematic (`sch_layout.py`):** Replaced flat grid schematic output with a hierarchical root sheet + one left-to-right sub-sheet per `functional_block` on KiCad's `2.54 mm` grid, with top power-rail buses, bottom `GND` bus, non-overlapping drop lanes, and `0` KiCad ERC errors/warnings.
- **Local MCP Server (`prompt2gerber mcp` & `mcp install`):** Added zero-dependency JSON-RPC 2.0 stdio MCP server (`mcp_server.py`) exposing typed `search`, `pins`, `sch_build`, `pcb_build`, and `build` tools, automatic local MCP config generation during `--init` (`.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json`), and `prompt2gerber mcp install --agent ...` for global-config clients.
- **Hardware Review Skill (`review`):** Packaged a 6-axis hardware audit skill (`SKILL.md`, `review_tool.py`, `guidelines_base.md`) into `--init` templates, pre-initializing `docs/review/guidelines.md` and referencing Tabula Rasa review gates in `agent_instructions.md.tmpl`.
- **Hardware Bring-Up Guide & Test-Point Rule:** Added `missing_test_point` warning in `group_rules.py`, test-point guidance in `agent_instructions.md.tmpl`, and deterministic `fab/reports/bringup.md` generation (`bringup.py`) with probe-point power-off continuity and current-limited power-on voltage tables.

### Fixed
- **Polygon Edge-Crossing Detection:** Added Liang-Barsky segment-vs-rectangle intersection (`_segment_intersects_rect`) in `_evaluate()` so movable components cannot straddle long `outline_polygon_mm` edges.

### Added
- **Fixed Anchor Edge-Clearance Guardrail:** `find_fixed_constraint_conflicts()` now validates fixed anchor pads against `board.edge_clearance_mm` (unless `edge_flush` is set on edge connectors), with matching guidance in `agent_instructions.md.tmpl`.

### Changed
- **Courtyard Safety Margin:** `_evaluate()` in `annealer.py` applies a `0.15 mm` minimum courtyard margin to prevent touching-courtyard `courtyards_overlap` DRC violations.

### Removed
- **Removed `--force` CLI Flag from `--init`:** `--init` strictly requires a new or empty directory; existing workspaces are updated safely via `--update`.

## [0.1.6] - 2026-12-04

### Added
- **Fabricator Profiles (`--fab jlcpcb|pcbway|oshpark`):** Added `fabricators.py` with built-in manufacturing minimums for JLCPCB, PCBWay, and OSHPark, `--fab` CLI option on `--init`, `pcb build`, `build`, and `generate`, KiCad `DesignSettings` and `.kicad_pro` rule synchronization in `pcb_adapter.py`, constraint validation in `find_fixed_constraint_conflicts()`, and mandatory fabricator selection guidance in `agent_instructions.md.tmpl`.
- **PCBA Assembly & 3D Deliverables:** Added `export_assembly_and_step()` in `pcb_adapter.py` and `pipeline2.py` to export Pick-and-Place CPL CSV (`kicad-cli pcb export pos`), grouped JLCPCB-ready BOM CSV, and 3D STEP model (`kicad-cli pcb export step`) under `fab/` and `build_report.json`.
- **FastRoute Differential Pairs, Length Matching & Diagnostics:** Added `differential_pairs`, `length_matching_groups`, and `no_neckdown_classes` to `constraints.json`, `.pairs`/`.tune` generation, fabricator-derived `--router.min_trace_width_um` / `--router.copper_to_edge_clearance_um`, `--diagnose`, and `--multi-start` / `--max-time` / `--router.max_bend_angle` preset tuning.
- **CLI Speed Presets & Optional SVG (`[M6]`/`[M7]`):** Added `--fast` (`400` iters, `4` passes, `1` retry, skips `kicad-cli pcb export svg`) and `--thorough` (`4000` iters, `20` passes, `3` retries) presets to `pcb build`, `build`, and `generate`.
- **Multi-OS CI Matrix & Cross-Platform KiCad Discovery:** Added `ubuntu-latest` and `macos-latest` to `.github/workflows/ci.yml` and extended `discovery.py` (`find_kicad_cli`, `find_kicad_python`, `SharedSupport` on macOS, `/usr/bin` / `/usr/local/bin` / `/snap/bin` on Linux) + OS-specific `doctor` hints.

### Changed
- **Dense-Board Placer Convergence & Memoization:** Auto-scaled simulated annealing iterations in `run_pipeline2()` (`max(place_iterations, movable_count * 150)`) and memoized `_component_half_extents` per `(ref, rot)` inside `place_board()`.
- **Strict CI Dependencies:** Enforced `uv sync --locked --dev` without fallback in `.github/workflows/ci.yml`.
- **CLI Modularization (`[M1]`):** Split `src/prompt2gerber/cli.py` into focused Typer sub-modules under `src/prompt2gerber/cli/` (`__init__.py`, `common.py`, `cache.py`, `components.py`, `pcb.py`, `sch.py`, `analog.py`, `kicad_tools.py`).
- **Project Status:** Updated `README.md` status badge and `Project Status` section from `Planning` to `Alpha`.

### Fixed
- **Colocated `MountingHole` Anchors:** Allowed anchored `MountingHole` components colocated (`<= 0.5 mm`) with `board.mounting_holes` in `find_fixed_constraint_conflicts()`.
- **SKiDL ERC & Netlist Noise:** Marked unused non-`INPUT`/non-`PWRIN` pins as `NC` before `ERC()` and removed virtual `PWR_FLAG` parts before `generate_netlist()` in `sch_compiler.py`.
- **Linux `test_doctor` Compatibility:** Replaced global `os.name` monkeypatching in `test_doctor.py` with `discovery._is_windows()` so Python 3.13 `pathlib.Path` does not attempt to instantiate `WindowsPath` on `ubuntu-latest`.

### Removed
- **Java FreeRouting Backend:** Removed `jre_manager.py`, `FreeRoutingRunner`, `--router`, and Java/FreeRouting checks from `doctor` in favor of the standalone native Rust `FastRoute` router.

## [0.1.5] - 2026-12-03

### Added
- **Default Rust Autorouter (`FastRoute` v0.1.16):** Portable multi-OS binary manager (`fastroute_manager.py`), `FastRouteRunner` with native JSON reporting and `--router.min_trace_width_um=200` / `--router.copper_to_edge_clearance_um=500`, `--router fastroute|freerouting` CLI option (default `fastroute`), and `prompt2gerber doctor` integration.
- **Routed Track & Via Avoidance in Stitcher:** `extract_board_geometry()` now extracts `routed_tracks` and `routed_vias`, and `compute_stitching_vias()` keeps `0.35 mm` clearance from existing non-plane tracks and all vias.
- **Project Review Skill & Release Gates:** Added `.agents/skills/review/` with `review/guidelines.md`, and enforced matching `CHANGELOG.md` entries for every release tag in `AGENTS.md` and `.github/workflows/release.yml`.

### Changed
- Clarified Windows/macOS/Linux target status in `README.md` (only Windows currently verified).
- Exited `run_pipeline2()` closed-loop retries immediately when `unrouted == 0 and placement.overlaps == 0`.

### Fixed
- Passed `pcbnew.F_Cu` to `PCB_VIA.GetWidth()` in `pcb_adapter.py` to prevent KiCad 10 wxWidgets assertion popups.

## [0.1.4] - 2026-12-02

### Added
- Headless FreeRouting execution (`--gui.enabled=false` in `FreeRoutingRunner`).
- Generic custom PCB polygon outlines (`board.outline_polygon_mm`) in KiCad `Edge.Cuts`, copper plane zones, simulated annealing placement, and GND stitching.
- Double-sided placement support (`side: "top" | "bottom"` in `AnchorPlacement`, `pcb_adapter.py`, and `annealer.py`).
- Deterministic label-based `.kicad_sch` schematic fallback (with `extends` flattening and `PWR_FLAG`) plus `kicad-cli sch export svg` preview.
- Live progress streaming for `pcb build` / FreeRouting passes, and append-only `fab/reports/build_history.jsonl` logging (`sch build`, `pcb build`, `build`, `generate`).
- `docs/prompt-examples.md` with intent-first prompt examples.

### Changed
- Deferred copper plane zone creation (`B.Cu`, `In1.Cu`) until after Specctra SES import to prevent FreeRouting `SearchTreeObject.shapeLayer` crashes on multi-layer boards.
- Enforced KiCad footprint courtyards, `keepout_zones`, `mounting_holes`, pin-count-scaled escape margin, and 5 mm grid congestion in `annealer.py`.
- Added closed-loop `layout_retries` in `run_pipeline2` and a guardrail skipping FreeRouting when `placement.overlaps > 0`.
- Split multi-line `kicad_default` DSN classes per `net_class` in `dsn_patcher.py`.

## [0.1.3] - 2026-12-01

### Changed
- Made schematic and PCB human review gates mandatory in `agent_instructions.md.tmpl`.
- Updated package author handle to `nitrogene` in `pyproject.toml`.

## [0.1.2] - 2026-12-01

### Added
- `prompt2gerber pins <Library:Symbol>` command with lazy-cached O(N) KiCad `.kicad_sym` pinout extraction (`extends` inheritance supported).
- Default `GND` and `default` `net_classes` in `_starter_constraints()` and `width_mm` alias support in `DsnPatcher`.

### Changed
- Required datasheet reading/extraction (`datasheet-extract`) for all active/complex ICs in `agent_instructions.md.tmpl` and `datasheet_extract_skill.md.tmpl`, even when a KiCad symbol already exists.

## [0.1.1] - 2026-11-30

### Added
- PyPI package metadata (`authors`, `keywords`, `classifiers`, `urls`) in `pyproject.toml`.
- Automated PyPI Trusted Publishing (`publish-pypi` job) in `.github/workflows/release.yml`.

## [0.1.0] - 2026-11-30

### Added
- **CLI & Packaging (`uv tool`):** `pyproject.toml` with `prompt2gerber` entry point, `doctor` environment audit (`Python`, `skidl`, `kicad-cli`, KiCad libraries, `Java 25+`, `FreeRouting`), `cache path/clean`, and `smoke` end-to-end check.
- **Pydantic Schemas & Component DB:** `netlist.json` (`Netlist` with `power_rails`, `functional_blocks`, `nets`, `board_hints`), `constraints.json` (`BoardConstraints`), `manifest.json` (`PcbManifest`), and `data/components/` seeded from `../OBD2` datasheets with `components sync/datasheet/list/validate/approve`.
- **Lazy KiCad Indexer:** `prompt2gerber search` with lazy-cached indexing of KiCad symbol (`.kicad_sym`) and footprint (`.pretty`) libraries.
- **Multi-Agent Scaffolder (`--init <Project> --agent <Agent>`):** Generates standalone KiCad PCB workspaces with embedded agent instructions and `datasheet-extract` skill for `antigravity`, `claude`, `copilot`, `mistral`, `codex`, `cursor`, and `windsurf`.
- **Pipeline 1 (`sch build` / `sch generate`):** Deterministic component-group validation (`group_rules.py`), SKiDL `.net`/`.kicad_sch` compilation with automatic `PWR_FLAG`, `kicad-cli sch erc`, ported TPS54331 Type II buck compensation (`analog buck`), and agnostic LLM + ERC repair loop.
- **Pipeline 2 (`pcb build`):** Isolated KiCad `pcbnew` / `kicad-cli` adapter, ported EMC physics (`emc_physics.py`), simulated annealing placement (`annealer.py`), Specctra DSN net-class patching (`dsn_patcher.py`), headless FreeRouting CLI runner, SES metrology (`dsn_metrics.py`), GND stitching vias (`stitcher.py`), DRC check, and Gerber/Excellon/SVG export.
- **Unified Orchestration & CI/CD:** `prompt2gerber build` and `prompt2gerber generate` generating `fab/reports/build_report.json` and `build_report.md`, plus GitHub Actions CI (`ci.yml`) and tag-triggered Release (`release.yml`).
