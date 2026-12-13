# DFM, Placement & Assembly (`dfm-assembly`)

Self-contained rules for board-edge clearances, component courtyards, solder mask bridges, mechanical holes, thermal reliefs, and PCBA cost trade-offs.

---

## `dfm-001` — Copper-to-Board-Edge Clearance

- **Context / Why:** V-scoring and milling cutters fracture fiberglass and smear exposed copper along the board perimeter, causing shorts between internal planes or delamination during depanelization.
- **Rule & Thresholds:**
  - Keep routed copper traces, pads, and pours at least **`0.30 mm`** inside routed board edges (`>= 0.50 mm` along V-cut / breakaway edges).
  - For edge-flush connectors (e.g., USB-C or RJ45 whose shield/body overhangs the edge), explicitly mark `edge_flush: true` on the anchor so only non-flush pads are checked against `board.edge_clearance_mm`.
- **`prompt2gerber` Mapping:** Configured via `constraints.json -> board.edge_clearance_mm` (default `0.50 mm`, floored at `profile.min_edge_clearance_mm`), checked by `find_fixed_constraint_conflicts()` and passed to FastRoute via `--router.copper_to_edge_clearance_um`.

---

## `dfm-002` — Courtyard Non-Overlap & Minimum Safety Gap

- **Context / Why:** Pick-and-place nozzles, solder fillets, and AOI inspection require clearance around every component body; touching courtyards trigger KiCad `courtyards_overlap` DRC errors and assembly tombstoning/bridging.
- **Rule & Thresholds:**
  - Enforce **`>= 0.15 mm`** minimum gap between adjacent component courtyards (IPC-7351B nominal/least density margin).
  - Never allow movable components to straddle concave `outline_polygon_mm` edges.
- **`prompt2gerber` Mapping:** Enforced by `annealer.py` (`_evaluate()`, `_segment_intersects_rect`, and `find_fixed_constraint_conflicts()`).

---

## `dfm-003` — Solder Mask Bridges & Fine-Pitch Reflow

- **Context / Why:** On `<= 0.5 mm` pitch QFP/QFN/BGA pads, missing solder-mask dams between adjacent pins allow molten solder to wick sideways during reflow, creating pin-to-pin solder bridges.
- **Rule & Thresholds:**
  - Verify fabricator solder-mask bridge capability (`>= 0.075–0.10 mm` green solder-mask sliver; note white/black/matte masks often require wider bridges `>= 0.12–0.15 mm`).
  - Keep silkscreen text (`>= 0.15 mm` stroke width, `>= 0.8–1.0 mm` height) outside pad solder-mask openings and component courtyards so legends remain readable and never contaminate pads.
- **`prompt2gerber` Mapping:** `pcb_adapter.py` (`_PCBNEW_APPLY_PLACEMENT_SCRIPT`) automatically repositions silkscreen `Reference` labels outside neighboring component bounding boxes.

---

## `dfm-004` — PTH vs. NPTH Mounting Holes, Keepouts & Thermal Relief

- **Context / Why:** Confusing plated (PTH) vs. non-plated (NPTH) holes shorts mounting screws to internal copper planes, while missing thermal reliefs on large copper pours makes hand/reflow soldering of component pins fail due to heat sinking.
- **Rule & Parameters:**
  - Clearly annotate PTH vs. NPTH mechanical slots/holes (`board.mounting_holes`) and keep `>= 0.5–1.0 mm` radial keepout around screw heads/standoffs.
  - On general pad-to-pour connections, use **thermal relief** (`0.254 mm` / 10 mil gap, `0.254 mm` spoke width, `4` spokes standard or `2` spokes for minimal heat sink) — reserving **full solid connection** (`ZONE_CONNECTION_FULL`) for high-current/thermal EPAD vias and internal plane zones (`power-005`).
- **`prompt2gerber` Mapping:** `annealer.py` and `stitcher.py` enforce `mounting_holes` and `keepout_zones` exclusion; `pcb_adapter.py` repairs starved internal thermal zones via `ZONE_CONNECTION_FULL`.

---

## `dfm-005` — Single-Sided vs. Double-Sided Reflow & PCBA Cost

- **Context / Why:** Placing SMD parts on `B.Cu` requires a second solder paste stencil, second pick-and-place setup, and double-sided reflow (plus glue/fixture for heavy `B.Cu` parts), significantly increasing PCBA cost.
- **Rule & Decision:**
  - Default to **single-sided SMD placement (`F.Cu`)**.
  - Enable bottom-side passives (`--double-sided`) only when single-sided placement fails with overlaps on dense boards, or when BGA/QFN decoupling inductance strictly requires back-side caps (`power-003`).
  - Restrict `B.Cu` placement to **2-pin SMD passives** (resistors/capacitors, never heavy ICs/connectors).
- **`prompt2gerber` Mapping:** Controlled via `--double-sided` (`allow_bottom_passives` in `annealer.py`, with a `5.0` cost penalty per `B.Cu` passive so `F.Cu` is always preferred first).

---

## `dfm-006` — Hardware Bring-Up Test Points for Power Rails & GND

- **Context / Why:** Without dedicated exposed probe pads on `GND` and every regulated power rail (`3V3`, `5V`, `1V1`, etc.), bring-up testing risks shorting fine-pitch IC pins with oscilloscope ground clips or multimeter probes.
- **Rule & Requirements:**
  - Place at least one `Connector:TestPoint` (e.g., `TestPoint:TestPoint_Pad_D1.5mm`, `role: "test_point"`) on `GND` and on every declared power rail in `netlist.json -> power_rails`.
- **`prompt2gerber` Mapping:** Checked by `engines/group_rules.py` (`missing_test_point`), `migration_audit.py` (`missing_test_points`), and documented in `bringup.py` (`fab/reports/bringup.md`).
