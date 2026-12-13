# Backlog (TODO)

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Pipeline 2 (Schematic → PCB) & FastRoute Enhancements

- [x] **Targeted placement ↔ routing retry loop (`--diagnose`):** Use FastRoute `diagnose` / `unrouted_details` in `pipeline2.py` to selectively expand escape margins or relax spacing only around congested components/unrouted nets instead of uniformly inflating `routing_margin` across the entire board.
- [x] **FastRoute native SMD fanout (`--router.fanout.enabled=true`):** Enable FastRoute's built-in SMD fanout stage (at least on boards with fine-pitch QFN/BGA packages) before inventing a custom Python pre-fanout.
- [x] **Stackup-aware 3D length matching (`--layer-heights`):** Pass fabricator stackup layer heights from `fabricators.py` to FastRoute `--layer-heights` on 4+ layer boards so via vertical lengths are included in `--pairs` and `--tune`.
- [x] **Parallel FastRoute optimizer (`--optimizer-mode=parallel`):** Enable FastRoute's parallel post-routing optimizer in `FastRouteRunner` for faster convergence (especially with `--thorough`).
- [x] **Deterministic pre-fanout for GND & fine-pitch packages:** Add short fanout stubs and locked vias to ground/power planes for `GND` pads and fine-pitch QFNs/connectors before DSN export so FastRoute starts with clear routing channels.
- [x] **Congestion-aware & double-sided placement (`annealer.py`):** Add coarse-grid ratsnest congestion estimation and bus/differential-pair crossing penalties to the simulated annealing score, and allow unconstrained passives (e.g., decoupling caps) to flip to `B.Cu` on dense/multi-layer boards.
- [x] **Richer Specctra DSN rule patching (`dsn_patcher.py`):** Support per-`net_class` via sizes and layer-restriction rules in DSN patching (e.g., keeping high-speed/RF nets on layers adjacent to reference planes).
- [x] **Multi-candidate selection via `.ses` metrology (`analyze_ses_file`):** Covered by default FastRoute `multi_start=4` + `--optimizer-mode=parallel` (and `.ses` metrology reporting in `pipeline2.py`).
- [x] **Automatic post-DRC repair loop:** When `kicad-cli pcb drc` reports residual violations after `import_ses` + `add_stitching_vias`, automatically filter conflicting stitching vias or trigger a targeted FastRoute re-route pass.

## Backlog

- [ ] **Redefine `--fast` iteration mode:** Now that `--thorough` (`4000` iters, `20` passes, `3` retries, `multi_start=4`) is the default build preset, design and benchmark a dedicated `--fast` mode for rapid iteration.
- [ ] Optional GitHub PR contribution workflow for approved components & custom footprints/3D models (`prompt2gerber components contribute <file.json>` / `approve --pr` via `gh` CLI), including missing `.kicad_mod` / `.step` assets from `libs/footprints/` into `data/footprints/`, with official KiCad footprints taking precedence and marking superseded community footprints `deprecated`.
- [ ] Optional 3D enclosure generation (`--enclosure` on `pcb build` / `build` or `prompt2gerber enclosure build .`) producing parametric OpenSCAD (`.scad`) + `.stl` shells under `fab/enclosure/` from `board.outline_polygon_mm` / dimensions, `mounting_holes` standoffs, and edge-mounted `anchors` cutouts.
- [x] **Conditional FastRoute `GND` class skipping (`--router.autorouter.ignore_net_classes`):** Skip routing `GND` only on 4+ layer boards with a dedicated internal `GND` plane (avoid on 2-layer boards where split ground islands can occur).
- [x] **Controlled fallback neck-down (`--router.neck_width_um`):** On a retry after `unrouted > 0`, allow bounded neck-down down to `profile.min_track_width_mm` for failing connections while keeping `--no-neckdown-classes` intact.
- [ ] **Live routing viewer flag (`--live`):** Expose FastRoute `--live[=PORT]` on `prompt2gerber pcb build` for interactive visual debugging.
- [ ] **Incremental session seeding (`--initial-session`):** Reuse a previous `.ses` checkpoint when placement is locked across routing passes.
- [ ] **Deterministic FastRoute budgets (`--time-limit-mode=count` / `--no-time-limits`):** Optional deterministic mode for reproducible CI/benchmark runs independent of CPU load.
- [x] **Curated PCB Design Knowledge Base (Docs First):** Build `data/knowledge/` with per-topic folders (`rules/`, `stackup/`, `bga-fanout/`, `power/`, `si-emc/`, `dfm-assembly/`, `interfaces-esd/`, `calibration/`), numbered rules (`rules-001`, `power-001`, etc.) in each `<topic>/README.md`, and `sources.md` mapping rules to URLs and standards/revisions from [WindyPro-rourou/pcb-design/references](https://github.com/WindyPro-rourou/pcb-design/tree/main/references), [szymontex/codeyourpcb/docs/pcb-knowledge](https://github.com/szymontex/codeyourpcb/tree/main/docs/pcb-knowledge), and [Averyy/pcbparts-mcp/data/design-rules](https://github.com/Averyy/pcbparts-mcp/tree/main/data/design-rules).
- [x] **Machine-Readable Knowledge Base (`design-rules.json` + `kb` CLI):** Extract numeric thresholds from `data/knowledge/` into `data/knowledge/rules/design-rules.json`, package `data/knowledge/` in `pyproject.toml`, expose `prompt2gerber kb` (+ `kb_search`/`kb_show` MCP tools), and wire thresholds and `rule_id` traceability into `migration_audit.py`, `group_rules.py`, and EDA engines.
