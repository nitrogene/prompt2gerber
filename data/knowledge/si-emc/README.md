# Signal Integrity & EMC (`si-emc`)

Self-contained rules for reference plane continuity, differential pairs, skew matching, crosstalk (`3W`/`5W`), and return-path vias.

---

## `si-001` — Unbroken Reference Planes (Return-Path Continuity)

- **Context / Why:** High-frequency return current does not take the shortest DC path — it flows directly beneath the signal trace on the adjacent reference plane (path of least inductance). Crossing a split or cutout forces return current to detour around the slot, creating a large loop antenna that causes ringing, ground bounce, and EMI failure.
- **Rule:**
  - Never route high-speed single-ended or differential traces (`USB`, `HDMI`, `Ethernet`, `SPI > 25 MHz`, `SDIO`, clocks) across any split, slot, or keepout in the adjacent reference plane (`In1.Cu` `GND` on 4L).
  - Route sensitive analog signals on a quiet layer/zone away from switching regulators and high-speed clocks; tie `AGND` and `DGND` at a single star point near the ADC/DAC (or keep a single unified solid `GND` plane with strict component partitioning).
- **`prompt2gerber` Mapping:** On 4+ layers, `import_ses` fills `In1.Cu` as a continuous `GND` plane; restrict sensitive nets to `["F.Cu"]` via `constraints.json -> net_classes.<class>.layers`.

---

## `si-002` — Differential Pair Geometry & Coupling

- **Context / Why:** Differential signaling (`USB`, `HDMI TMDS`, `CAN`, `Ethernet`, `LVDS`) relies on tight, symmetric electromagnetic coupling between `P` and `N` to maintain `90–100 ohm` differential impedance and reject common-mode noise.
- **Rule & Thresholds:**
  - Maintain identical trace width and layer assignment on both `P` and `N` (`100%` symmetry).
  - Hold intra-pair spacing (`s`) constant within `±10%` along the full route (gap changes shift `Z_diff`).
  - Keep stubs at `0 mm` (no T-branches; route `Connector -> ESD pad -> Series R -> IC` inline).
  - Typical protocol targets: **USB 2.0:** `90 ohm` diff; **HDMI TMDS / Ethernet / LVDS:** `100 ohm` diff; **CAN:** `120 ohm` diff.
- **`prompt2gerber` Mapping:** Declare pairs in `constraints.json -> differential_pairs` (`p`, `n`, `gap_mm`, `skew_mm`) and add their net class to `no_neckdown_classes` so FastRoute generates `.pairs` and preserves full trace width at pins.

---

## `si-003` — Differential Pair Intra-Pair Skew & Length Matching

- **Context / Why:** Length mismatch (`delta_L`) between `P` and `N` converts differential signal energy into common-mode noise (EMI) and closes the receiver eye diagram.
- **Rule & Thresholds:**
  - **HDMI TMDS / high-speed SerDes:** keep intra-pair skew `<= 0.5–1.0 mm` (and inter-pair skew within protocol budget).
  - **USB 2.0 High-Speed (`480 Mbps`):** `<= 3.81 mm` (150 mil) max mismatch; optimum route `<= 50–75 mm` (`<= 0.5 ns` one-way delay at `~67 ps/cm`).
  - **Parallel buses (`SPI > 25 MHz`, `QSPI`, `DDR`):** match `CLK` vs `DATA` within `length_matching_groups`.
  - When length-tuning with meanders, keep spacing between meander legs `>= 3W` (`5W` preferred) to avoid self-coupling shortcuts.
- **`prompt2gerber` Mapping:** Configure `differential_pairs` (`skew_mm`) and `length_matching_groups` in `constraints.json`; `pipeline2.py` passes `--pairs`, `--tune`, and `--layer-heights` (3D via vertical length) to FastRoute and reports achieved lengths/skew via `analyze_ses_file()`.

---

## `si-004` — 3W / 5W Crosstalk Separation Rule

- **Context / Why:** Electric and magnetic fields around a switching trace couple into adjacent parallel traces (`NEXT` / `FEXT` crosstalk), causing false triggers on clocks/resets or noise in analog lines.
- **Rule & Thresholds:**
  - **3W Rule:** Maintain center-to-center spacing `>= 3 * W` (edge-to-edge gap `>= 2 * W`) between high-speed traces or differential pairs and neighboring signals for **`< 70%` crosstalk coupling**.
  - **5W Rule:** Maintain center-to-center spacing `>= 5 * W` for **`< 5%` crosstalk coupling** on sensitive analog lines, clock nets, or meander tuning legs.
  - Keep parallel run lengths with unrelated high-speed nets as short as possible.
- **`prompt2gerber` Mapping:** Set per-class `clearance_mm` in `constraints.json -> net_classes` and `separation_rules` for critical victim/aggressor pairs.

---

## `si-005` — Reference Layer Transitions & Return Vias

- **Context / Why:** When a high-speed trace transitions from `F.Cu` (referenced to `In1.Cu` `GND`) to `B.Cu` (referenced to `In2.Cu` `PWR` or `B.Cu` pour), the return current needs a low-inductance vertical path between reference planes; otherwise it radiates across the board.
- **Rule:**
  - Limit high-speed net layer changes (`max <= 2–4` vias per high-speed net).
  - Whenever a high-speed signal changes reference layers, place a **`GND` stitching via within `<= 2x` via spacing (`~1–2 mm`)** of the signal via to provide a direct return-current bridge.
- **`prompt2gerber` Mapping:** Prefer single-layer routing (`layers: ["F.Cu"]`) for short high-speed pairs where possible, and run `stitcher.py` (`compute_stitching_vias`) after routing.

---

## `si-006` — High-Frequency Guarding & Board-Edge Via Stitching

- **Context / Why:** Parallel-plate cavities formed by `GND` and `PWR` planes resonate at frequencies where board dimensions equal `lambda/2`, radiating RF energy from the PCB edges.
- **Rule & Spacing:**
  - Place a perimeter fence of `GND` stitching vias around board edges and RF/clock corridors spaced at **`<= lambda / 10`** (or every `2.54–10 mm` depending on highest harmonic; `2.54 mm` for RF/coaxial stripline corridors, `10 mm` default general board stitching).
  - Maintain edge clearance (`dfm-001`) and `0.35 mm` clearance from existing non-plane tracks and vias.
- **`prompt2gerber` Mapping:** `stitcher.py` (`compute_stitching_vias`) automatically injects collision-free `GND` stitching vias on a `10.0 mm` grid (configurable), filtered post-DRC by `repair_drc_violations()`.
