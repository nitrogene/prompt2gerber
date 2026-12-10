# Backlog (TODO)

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Open Ideas & Enhancements

- [ ] Optional GitHub PR contribution workflow for approved components (`prompt2gerber components contribute <file.json>` / `approve --pr` via `gh` CLI).
- [ ] Optional 3D enclosure generation (`--enclosure` on `pcb build` / `build` or `prompt2gerber enclosure build .`) producing parametric OpenSCAD (`.scad`) + `.stl` shells under `fab/enclosure/` from `board.outline_polygon_mm` / dimensions, `mounting_holes` standoffs, and edge-mounted `anchors` cutouts.
