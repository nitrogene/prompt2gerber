# Stackup & Layer-Count Prediction (`stackup`)

Self-contained rules for selecting layer count, stackup order, impedance geometry, and plane continuity.

---

## `stackup-001` — Combined Layer-Count Prediction (`max(package_floor, ceil_even(signal + planes))`)

- **Context / Why:** Global pin density alone under-predicts layers when a single large BGA concentrates hundreds of pins in a small area, while adding planes *on top* of package-floor tables double-counts layers (over-predicting 8L for a simple 4L MCU board).
- **Rule & Formula:**
  - `Layers = max(package_floor, ceil_even(signal_layers + plane_layers))`
  - **Package Floor (`package_floor`):**
    - `2 layers`: Simple SMD/THT (`>= 0.5 mm` pitch, no BGA, no controlled-impedance differential pairs).
    - `4 layers`: Fine QFP/QFN (`0.4–0.5 mm` pitch), differential pairs (`USB`, `HDMI`), or small `0.8 mm` BGAs (`<= 144` balls).
    - `6 layers`: `0.65 mm` BGAs, `>= 200`-ball BGAs (`BG256`/`BG381`), or dense multi-bus designs.
    - **HDI / `> 6` layers alert:** `<= 0.5 mm` pitch BGAs or designs requiring microvias/buried vias exceed standard through-hole fabrication; warn the user and propose a TQFP/QFN or `0.8 mm` BGA alternative.
- **Decision & Exceptions:** Always round to an **even** layer count. If the user's prompt specifies a layer count below the computed floor (e.g., 4 layers with a 381-ball BGA), stop and ask the user before running Pipeline 2.
- **`prompt2gerber` Mapping:** Enforced in `agent_instructions.md.tmpl` and checked by `migration_audit.py` (`layer_count_vs_package_density`, `layer_count_vs_diff_pairs`).

---

## `stackup-002` — Pin-Density & Routing Demand Heuristics

- **Context / Why:** Even without large BGAs, dense boards with high net counts can saturate `F.Cu` and `B.Cu` routing channels.
- **Rule & Formulas:**
  1. **Quick pin-density heuristic:**
     - `signal_layers = max(2, ceil((total_pins / board_area_cm2) / 20))`
     - Assumes `~20–25 pins/cm²` per signal layer at `0.10–0.15 mm` routing pitch.
  2. **IPC-2221 routing demand estimate (when net count is known):**
     - `Demand (mm) = num_nets * avg_net_length_mm` (typically `25–50 mm` or `2–4x` average component diagonal)
     - `Layer_Capacity (mm) = routable_area_mm2 * channel_utilization / (trace_width_mm + clearance_mm)` (where `routable_area = 0.60–0.70 * board_area` and `channel_utilization = 0.40–0.50`)
     - `signal_layers = max(2, ceil(Demand / Layer_Capacity))`
  3. **Plane layers (`plane_layers`):** Add `2` (`GND` + `PWR`) when `>= 2` power rails, high-speed differential buses, or `> 2` layers are needed; `0` on simple 2L boards.
- **`prompt2gerber` Mapping:** Drives `constraints.json -> board.layers` and `board.width_mm` / `height_mm`.

---

## `stackup-003` — Standard 4-Layer & 6-Layer Stackups (IPC-2221 §6.4)

- **Context / Why:** Asymmetric stackups warp during reflow, and placing signal layers far from reference planes degrades impedance control and increases EMI.
- **Rule & Configurations:**
  - **4-layer standard:** `F.Cu (Signal) / In1.Cu (Solid GND) / In2.Cu (Power) / B.Cu (Signal)`.
  - **6-layer preferred (matched impedance):** `S1 / P1 (GND) / S2 / S3 / P2 (PWR) / S4` — every signal layer (`S1..S4`) is immediately adjacent to a reference plane.
  - **Avoid** `S1 / S2 / P1 / P2 / S3 / S4` for impedance-controlled designs because outer layers `S1`/`S4` sit much farther from `P1`/`P2` than inner layers.
- **Decision & Exceptions:** On `prompt2gerber` 4-layer boards, `import_ses` automatically fills `In1.Cu` and `B.Cu` with the primary plane net (`GND`) unless custom zones exist.
- **`prompt2gerber` Mapping:** `fabricators.py` (`resolve_layer_heights_mm`) supplies 4L dielectric heights (`[0.0, 0.21, 1.39, 1.60]` mm) to FastRoute `--layer-heights` for accurate 3D via length matching.

---

## `stackup-004` — Orthogonal Adjacent Signal Layers

- **Context / Why:** Two adjacent signal layers without an intervening ground/power plane (e.g., `S2`/`S3` in 6L or `F.Cu`/`B.Cu` in 2L) suffer strong broadside capacitive/inductive crosstalk when traces run parallel on top of each other.
- **Rule:** Route adjacent unshielded signal layers **orthogonally** (`0°` horizontal preference on one layer, `90°` vertical preference on the adjacent layer) to minimize parallel overlap area.
- **Decision & Exceptions:** Short escape stubs (`< 3 mm`) and differential pairs (`si-002`) may violate orthogonality locally as needed.

---

## `stackup-005` — Transmission Line Topologies, Impedance Formulas & Reference Planes

- **Context / Why:** High-speed edges (`USB`, `HDMI TMDS`, `Ethernet`, `RF`) behave as transmission lines; impedance mismatches cause signal reflections, eye closure, and EMC emissions.
- **Rule & Formulas (IPC-2221 / IPC-D-317):**
  - **Microstrip (outer layer over reference plane):**
    - `Z0 = (87 / sqrt(er + 1.41)) * ln(5.98 * h / (0.8 * w + t))` (valid for `w / h < 1`)
    - Propagation delay: `Tpd = sqrt(er_eff) / c` (`~60–70 ps/cm` on FR-4)
  - **Symmetric Stripline (inner layer centered between two planes, spacing `b = 2H + t`):**
    - `Z0 = (60 / sqrt(er)) * ln(4 * b / (0.67 * pi * (0.8 * w + t)))`
  - **Differential Microstrip:**
    - `Z_diff = 2 * Z0 * (1 - 0.48 * exp(-0.96 * s / h))`
  - **Differential Stripline:**
    - `Z_diff = 2 * Z0 * (1 - 0.347 * exp(-2.9 * s / b))`
  - *Parameters:* `er` = substrate dielectric constant (`4.2–4.5` FR-4), `h` = dielectric height to reference plane, `b` = plane-to-plane spacing, `w` = trace width, `t` = copper thickness, `s` = edge-to-edge gap between pair traces.
- **Decision & Exceptions:** Never route controlled-impedance traces across reference plane splits (`si-001`). Always confirm final trace/gap widths with the fabricator's stackup calculator for controlled-impedance orders.
- **`prompt2gerber` Mapping:** Restrict impedance-critical classes via `constraints.json -> net_classes.<class>.layers` (e.g., `["F.Cu"]` adjacent to `In1.Cu` `GND`) and `no_neckdown_classes`.
