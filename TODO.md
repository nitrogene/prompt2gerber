# TODO

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Bugs to Fix

- [x] **Post-DRC reroute FastRoute cache (`pipeline2.py`):** Remove `runtime_dir=ws` from `reroute_runner` so the post-DRC reroute pass reuses the centralized user cache (`get_default_runtime_dir()`) instead of re-downloading `fastroute` into the workspace.
- [x] **`ESP32-S3-WROOM-1` JLCPCB drill & courtyard mismatch (`pcb_adapter.py` / `data/footprints/`):** KiCad's stock `ESP32-S3-WROOM-1` has 0.20 mm EPAD thermal vias (triggering `drill_out_of_range` on JLCPCB `0.30 mm` min) and an oversized ~48×40.7 mm courtyard; auto-clamp/strip sub-minimum thermal vias or provide a JLCPCB-compliant footprint override.
- [x] **Placer `overlaps=0` vs KiCad DRC `courtyards_overlap` (`annealer.py` / `pcb_adapter.py`):** Investigate why `PinHeader_1x02` (`JP1`/`JP2`) overlapped in KiCad DRC despite `overlaps=0` in placement.
- [x] **Stronger `rigid_groups` / buck-loop cohesion (`annealer.py`):** Keep `TPS54331DR` (`U4`), `L1`, and `D2` together when grouped in `manifest.json` `rigid_groups` (`buck_power_loop`) instead of separating across the board.
- [x] **Local `libs/symbols/` & `libs/footprints/` resolution (`cli/` / `sch_compiler.py` / `pcb_adapter.py`):** Support `libs/symbols/` in `prompt2gerber pins`, generate project-local `sym-lib-table`/`fp-lib-table` during `sch build`, and allow flat `.kicad_mod` lookup under `libs/footprints/` as documented in `AGENTS.md`.
- [x] **Write `build_report.md` even on DRC fail (`pipeline2.py`):** Always emit `fab/reports/build_report.md` alongside `drc.json`, Gerbers, and 3D renders when DRC fails.

## New Features

- [ ] **3D enclosure generation & interactive 3D fit viewer (`--enclosure` / `enclosure build` / `enclosure ui`):** Generate parametric OpenSCAD (`.scad`) + `.stl` / `.step` enclosure shells under `fab/enclosure/` from `board.outline_polygon_mm` / dimensions, `mounting_holes` standoffs, and edge-mounted `anchors` cutouts, paired with an interactive local web UI (like `pcb_ui`, e.g. Three.js) displaying both the 3D PCB and enclosure with a **compact / exploded view** toggle to verify mechanical fit and connector/hole alignment.

## Backlog

- [ ] Optional GitHub PR contribution workflow for approved components & custom footprints/3D models (`prompt2gerber components contribute <file.json>` / `approve --pr` via `gh` CLI), including missing `.kicad_mod` / `.step` assets from `libs/footprints/` into `data/footprints/`, with official KiCad footprints taking precedence and marking superseded community footprints `deprecated`.
