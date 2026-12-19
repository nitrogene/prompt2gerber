# TODO

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Bugs to Fix

_No open bugs tracked._

## New Features

_No planned features queued._

## Backlog

- [ ] Optional GitHub PR contribution workflow for approved components & custom footprints/3D models (`prompt2gerber components contribute <file.json>` / `approve --pr` via `gh` CLI), including missing `.kicad_mod` / `.step` assets from `libs/footprints/` into `data/footprints/`, with official KiCad footprints taking precedence and marking superseded community footprints `deprecated`.
- [ ] Optional 3D enclosure generation (`--enclosure` on `pcb build` / `build` or `prompt2gerber enclosure build .`) producing parametric OpenSCAD (`.scad`) + `.stl` shells under `fab/enclosure/` from `board.outline_polygon_mm` / dimensions, `mounting_holes` standoffs, and edge-mounted `anchors` cutouts.
