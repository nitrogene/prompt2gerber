# Power Delivery, Decoupling & Thermal (`power`)

Self-contained rules for PDN decoupling, via inductance, switching regulator hot loops, thermal vias, and DC drop.

---

## `power-001` — Per-IC Decoupling & Package ESL

- **Context / Why:** Fast digital switching draws high `di/dt` current spikes before bulk caps or regulators can respond. Capacitor package parasitic inductance (ESL) limits high-frequency impedance (`Z = 2*pi*f*L`).
- **Rule & Measurements:**
  - Place at least one `100 nF` X7R/X5R ceramic capacitor per VCC/VDD pin pair as close to the IC as possible (`<= 2–3 mm`), rated at `>= 2x` operating voltage (accounting for DC bias capacitance loss on MLCCs).
  - Bulk capacitors (`>= 10 uF`, electrolytic/tantalum, or `BULK` reference) may sit farther from individual IC power pins (`<= 10 mm`) to serve the local rail reservoir without over-constraining HF placement.
  - Typical measured package ESL (AVX data):
    - `0508` reverse-geometry: `~600 pH` | `0612` reverse-geometry: `~610 pH`
    - `0603`: `~870 pH` | `1210`: `~980 pH` | `0805`: `~1050 pH` | `1206`: `~1200 pH`
- **Decision & Exceptions:** Use `0402` or `0603` for general decoupling (`0402` on dense BGAs/QFNs); avoid mixing multiple different small ceramic values in parallel without PDN analysis due to anti-resonance peaks (`power-002`).
- **`prompt2gerber` Mapping:** Add decoupling caps to `netlist.json` per IC power pin and group them in `manifest.json -> rigid_groups` or near the target IC.

---

## `power-002` — BGA/FPGA PDN Decoupling Baseline

- **Context / Why:** High-pin-count FPGAs/SoCs (`TQFP-144`, `BGA-256`) switch dozens of I/O and core logic gates simultaneously, requiring distributed low-inductance charge reservoirs across multiple rails (`VCCINT`, `VCCAUX`, `VCCIO`).
- **Rule & Baseline:**
  - **HF ceramics:** `100 nF` (`0402` or smaller) per ~2 power balls/pins, using a **single uniform HF value** (`100–200 nF`) unless PDN anti-resonance is simulated.
  - **Bulk capacitance:** `>= 15 uF` per ~10 power balls/pins, keeping total rail capacitance within the upstream regulator's soft-start / stability limits.
- **Decision & Exceptions:** Always follow the specific FPGA/MCU hardware checklist (e.g., Lattice ECP5 / RP2040 / ESP32) when it specifies exact per-pin capacitor values.
- **`prompt2gerber` Mapping:** Verified during datasheet extraction (`data/components/` / `libs/components/`) and schematic review before `sch build`.

---

## `power-003` — Cap-to-Plane Via Inductance

- **Context / Why:** A `10 mm` trace from a decoupling cap to a via adds `~5–8 nH` — far more inductance than the capacitor package itself (`~0.8 nH`) — rendering high-frequency decoupling ineffective.
- **Rule & Geometry:**
  - When power and ground planes are closely spaced (`<= 0.5 mm`, e.g., `F.Cu` to `In1.Cu` at `0.21 mm`), mount decoupling caps on the board face nearest the planes.
  - Place vias directly adjacent to the capacitor pads (`<= 0.3 mm` from pad edge), using short wide traces (`pad -> via`).
  - **Do not share** capacitor plane vias with active IC power/ground pins (sharing creates common-impedance noise coupling).
  - Where space permits on critical filters (e.g., ferrite pi-filters), arrange caps at `90°` to the bead and use 2–4 vias per pad (nearly halving connection inductance).
- **`prompt2gerber` Mapping:** `annealer.py` supports `--double-sided` (`allow_bottom_passives`) to place decoupling caps on `B.Cu` directly behind BGA/QFN power pins; `fanout.py` drops short locked vias directly at SMD `GND` pads.

---

## `power-004` — Switching Regulator (SMPS) Hot-Loop Minimization

- **Context / Why:** In a buck converter, the pulsed discontinuous current loop (`CIN -> high-side FET -> low-side FET/diode -> GND -> CIN`) has high `di/dt` and is the #1 source of radiated EMI and ground bounce on mixed-signal PCBs.
- **Rule & Layout:**
  - Place `CIN`, the switching IC, the catch diode (if external), and the inductor in a tight cluster on `F.Cu` with minimum loop area.
  - Keep the `SW` copper pour compact (enough for current, small enough to limit capacitive E-field coupling).
  - Route the sensitive `FB` (feedback) divider trace away from `SW` and underneath/away from the inductor, referencing analog/quiet `GND` at the IC.
  - Use a solid, unbroken `GND` plane on `In1.Cu` directly beneath the buck converter.
- **Decision & Exceptions:** For `TPS54331` designs, verify compensation and inductor sizing via `prompt2gerber analog buck`.
- **`prompt2gerber` Mapping:** Anchor or group buck components (`manifest.json -> rigid_groups`) and keep `FB` / `COMP` nets away from `SW` via `constraints.json -> separation_rules`.

---

## `power-005` — Thermal Via Stitching Under Exposed Pads (EPAD)

- **Context / Why:** QFN, VQFN, and SOIC-EP regulators/drivers rely on their exposed bottom pad for `> 70%` of heat dissipation into `In1.Cu` (`GND`) and `B.Cu` copper planes.
- **Rule & Geometry:**
  - Fill the exposed thermal pad area with an array of through-hole thermal vias (e.g., `3x3` = 9 vias at `0.30 mm` drill / `0.60 mm` pad on `~1.0–1.2 mm` grid, lowering `1 W` thermal rise to `~8°C` above ambient on `B.Cu`).
  - On `B.Cu` and `In1.Cu`, use **full direct copper connection** (no spoked thermal relief) on high-dissipation thermal vias and internal plane zones to maximize heat spreading.
  - Use a grid-patterned solder paste mask (`50–60%` coverage, e.g., `5x5` squares) on large EPADs to prevent component floating and solder voiding during reflow.
- **`prompt2gerber` Mapping:** `fanout.py` automatically drops a locked via-in-pad on large SMD `GND` thermal pads (`min(w, h) >= via_diameter + 0.2 mm`), and `pcb_adapter.py` (`repair_drc_violations`) switches starved internal plane zones (`In1.Cu`/`In2.Cu`) to `ZONE_CONNECTION_FULL`.

---

## `power-006` — High-Current DC Drop, Heavy Copper & IPC-9592

- **Context / Why:** Even when a trace does not overheat, long narrow power traces cause resistive voltage drop (`V_drop`) that can brown out logic rails or trip under-voltage lockouts during load transients.
- **Rule & Formulas:**
  - **DC Resistance:** `R = rho * L / (W * T)` where `rho_Cu = 1.72e-8 Ohm*m`, `L` = trace length (`m`), `W` = trace width (`m`), `T` = copper thickness (`1 oz = 35e-6 m`, `0.5 oz = 17.5e-6 m`, `2 oz = 70e-6 m`).
  - **Voltage Drop:** `V_drop = I * R` (keep `< 2–3%` of nominal rail voltage, e.g., `< 66–100 mV` on `3.3 V`).
  - Use star topology from the regulator output bulk cap to separate analog/digital loads rather than daisy-chaining high-current paths.
  - Above `5–10 A`, use `2 oz` outer copper or dedicated full copper planes (IPC-9592B power conversion derating).
- **`prompt2gerber` Mapping:** Widen high-current nets via `constraints.json -> net_classes` or `plane_nets`.

---

## `power-007` — SMPS Type II Loop Compensation & Phase Margin Target

- **Context / Why:** Current-mode buck converters (e.g., `TPS54331`) oscillate or exhibit excessive output ringing during load transients if the error amplifier Type II compensation (`Rz`, `Cz`, `Cp`) yields insufficient phase margin or a crossover frequency too close to `f_sw`.
- **Rule & Targets:**
  - Target crossover frequency `f_co` well below switching frequency (`f_co <= f_sw / 10`, e.g., `20 kHz` for `570 kHz` switching) and phase margin `>= 45°` (`65°` nominal design target).
  - Size `(Rz, Cz, Cp)` from effective derated output capacitance (`C_out_eff`), ESR (`R_esr`), and max load (`I_o_max`) using TI `SLVS839H` Eq. 16–28, snapping to `E96` standard values.
- **`prompt2gerber` Mapping:** Computed deterministically by `engines/analog/buck_compensation.py` (`prompt2gerber analog buck`).
