# Electrical, Trace, Clearance & Via Rules (`rules`)

Self-contained design rules for clearances, trace widths, current capacity, annular rings, and via geometry.

Detailed reference tables:
- [IPC-2221 Clearance & Current Tables](ipc-2221-tables.md)
- [Fabricator Capabilities Matrix (JLCPCB / PCBWay / OSHPark)](fabricator-capabilities.md)

---

## `rules-001` — Minimum Electrical Clearance by Voltage (IPC-2221 Table 6-1)

- **Context / Why:** Prevents dielectric breakdown, arcing, and dendritic leakage between adjacent conductors under peak DC or AC voltage, including transients.
- **Rule & Thresholds:** Size conductor-to-conductor spacing from peak working voltage using [IPC-2221 Table 6-1](ipc-2221-tables.md#table-6-1-minimum-electrical-clearance):
  - `0–15 V` / `16–30 V`: `0.10 mm` bare (`0.05 mm` conformal coated)
  - `31–100 V`: `0.60 mm` bare (`0.13 mm` coated)
  - `101–150 V`: `0.60 mm` bare (`0.40 mm` coated)
  - `151–300 V`: `1.25 mm` bare (`0.40 mm` coated)
  - `301–500 V`: `2.50 mm` bare (`0.80 mm` coated)
  - `501–750 V`: `5.00 mm` est. bare (`>= 0.80 mm` coated)
- **Decision & Exceptions:** Never go below the active fabricator's manufacturing clearance (`rules-002`) even when IPC-2221 allows `0.10 mm` at low voltage (e.g., JLCPCB 2L minimum is `0.127 mm`, PCBWay is `0.150 mm`). For mains AC (`230 VAC` -> `~325 V` peak), enforce `>= 2.50 mm` bare clearance (and verify creepage slots/isolation per IEC 60950/62368).
- **`prompt2gerber` Mapping:** Set `constraints.json -> net_classes.<class>.clearance_mm` (e.g., `"HV"` class for `> 30 V` nets) and `separation_rules`. Enforced by `DsnPatcher` and KiCad DRC.

---

## `rules-002` — Fabricator Minimum Geometry Profiles

- **Context / Why:** Selecting trace widths, clearances, or via drills tighter than a PCB house's standard capability triggers DFM holds, broken traces, drill breakout, or high-cost advanced process surcharges.
- **Rule & Thresholds:** Stay at or above the selected fabricator's standard floor (full table in [fabricator-capabilities.md](fabricator-capabilities.md)):
  - **JLCPCB (Std 2L / 4L):** `0.127 mm` (5 mil) trace/space on 2L (`0.100 mm` / 4 mil on 4L), `0.30 mm` drill on 2L (`0.20 mm` on 4L), `0.45 mm` min via diameter, `0.125–0.150 mm` annular ring, `0.25–0.30 mm` edge clearance.
  - **PCBWay:** `0.150 mm` (6 mil) trace/space, `0.20 mm` via drill, `0.50 mm` via diameter, `0.150 mm` annular ring, `0.30 mm` edge clearance.
  - **OSHPark (2L / 4L):** `0.150 mm` (2L) / `0.127 mm` (4L) trace/space, `0.254 mm` (10 mil) drill, `0.508 mm` via diameter, `0.100–0.127 mm` annular ring, `0.381 mm` edge clearance.
- **Decision & Exceptions:** Use comfortable margins (`0.20–0.25 mm` trace, `0.20 mm` clearance, `0.60/0.30 mm` via) on simple boards; drop toward `0.127–0.150 mm` only on dense/fine-pitch regions (`rules-003`).
- **`prompt2gerber` Mapping:** Set `constraints.json -> fabricator_profile` (`"jlcpcb"`, `"pcbway"`, `"oshpark"`). `fabricators.py` and `pcb_adapter.py` sync these minimums into KiCad `.kicad_pro` design rules and FastRoute CLI limits.

---

## `rules-003` — Fine-Pitch QFN/TQFP Escape vs. Net-Class Width

- **Context / Why:** Fine-pitch ICs (`0.4 mm` QFN-56 like RP2040, `0.5 mm` TQFP-144) have pad-to-pad gaps of `0.18–0.25 mm`. If `default` or `POWER` net classes use `0.25–0.40 mm` trace widths, the autorouter is geometrically unable to enter the pad and fails with `blocked` errors.
- **Rule & Thresholds:** When any component has pad pitch `<= 0.50 mm`:
  - Set `net_classes.default.track_width_mm` to `0.127–0.150 mm` and `clearance_mm` to `0.127–0.150 mm`.
  - Keep `net_classes.POWER.track_width_mm <= 0.25 mm` (or rely on bounded `--router.neck_width_um` down to `profile.min_track_width_mm` at pins, while widening trunks with copper pours/planes).
- **Decision & Exceptions:** Do not apply neck-down to controlled-impedance classes (`no_neckdown_classes`: `USB_DIFF`, `TMDS`).
- **`prompt2gerber` Mapping:** Checked by `migration_audit.py` (`fine_pitch_rule_too_wide`, `fine_pitch_power_too_wide`), preserved by `DsnPatcher` (no `0.20 mm` floor clamp), and retried with `--router.neck_width_um` in `pipeline2.py`.

---

## `rules-004` — Minimum Annular Ring & Land Sizing (IPC-2221 §9)

- **Context / Why:** Drill wander and registration tolerances shift holes off-center relative to copper pads. Insufficient annular ring causes drill breakout, weak solder joints, or open circuits on inner layers.
- **Rule & Formulas:**
  - `Annular Ring = (Pad Diameter - Drill Diameter) / 2`
  - `Land_min = a + 2b + c`, where:
    - `a` = maximum finished hole diameter (`mm`)
    - `b` = minimum annular ring: `0.03 mm` (internal supported), `0.05 mm` (external supported), `0.15 mm` (external unsupported)
    - `c` = standard fabrication allowance (IPC-2221 Table 9-1): `0.40 mm` (Level A), `0.25 mm` (Level B), `0.20 mm` (Level C); add `+0.05 mm` per oz above `1 oz` copper and `+0.05 mm` if `> 8` layers.
- **Decision & Exceptions:** Never allow design annular ring below maximum etchback. For standard JLCPCB/PCBWay prototypes, `0.30 mm` drill + `0.60 mm` pad gives `0.15 mm` annular ring (`0.45 mm` pad gives `0.075 mm` minimum).
- **`prompt2gerber` Mapping:** `fabricators.py` enforces `min_annular_ring_mm` and `min_via_diameter_mm`; `fanout.py` and `stitcher.py` use `max(min_via_diameter_mm, drill_mm + 0.2)`.

---

## `rules-005` — Via Aspect Ratio (`<= 5:1` Preferred)

- **Context / Why:** High aspect-ratio holes are difficult to clean and electroplate uniformly in the center of the barrel, leading to plating voids and barrel cracking under thermal cycling.
- **Rule & Formula:**
  - `Aspect Ratio = Board Thickness / Drill Diameter`
  - Keep `Aspect Ratio <= 5:1` for standard reliability (`<= 8:1` max for standard fab).
  - Example on a standard `1.6 mm` PCB: minimum preferred drill is `1.6 / 5 = 0.32 mm` (`0.30 mm` standard via = `5.3:1`, `0.20 mm` = `8:1`).
- **Decision & Exceptions:** Drop to `0.20 mm` drills (`8:1` on `1.6 mm` or `5:1` on `1.0 mm` PCB) only when escaping dense `0.5–0.8 mm` pitch packages on 4+ layers.
- **`prompt2gerber` Mapping:** Set `via_drill_mm` / `via_diameter_mm` per `net_class` in `constraints.json` (`DsnPatcher` generates the matching `(padstack ...)`).

---

## `rules-006` — Blind & Buried Via Minimum Drills (IPC-2221 Tables 9-4 / 9-5)

- **Context / Why:** Blind and buried vias require sequential lamination and controlled-depth or laser drilling, adding significant cost and DFM complexity.
- **Rule & Thresholds:** Standard `prompt2gerber` flows use **through-hole vias only**. If an HDI design explicitly requires blind/buried vias, minimum drill scales with dielectric thickness `h`:
  - **Buried (Table 9-4, Class 1/2/3):** `h < 0.25 mm -> 0.10/0.10/0.15 mm`; `0.25–0.50 mm -> 0.15/0.15/0.20 mm`; `> 0.50 mm -> 0.15/0.20/0.25 mm`.
  - **Blind (Table 9-5, Class 1/2/3):** `h < 0.10 mm -> 0.10/0.10/0.20 mm`; `0.10–0.25 mm -> 0.15/0.20/0.30 mm`; `> 0.25 mm -> 0.20/0.30/0.40 mm`.
- **Decision & Exceptions:** Always warn the user before introducing blind/buried vias (`stackup-001`, `bga-003`).

---

## `rules-007` — Trace Current Derating & Width Sizing (IPC-2221 §6.2)

- **Context / Why:** Resistive heating (`I^2 * R`) raises trace temperature above ambient (`dT`). Undersized traces overheat, delaminate copper, or cause excessive IR voltage drop (`power-006`).
- **Rule & Formulas (IPC-2221B §6.2):**
  1. `I = k * (dT ^ 0.44) * (A ^ 0.725)`
     - `I`: continuous current (`A`)
     - `dT`: allowable temperature rise **above ambient** (`°C`; use `10°C` conservative default, `20°C` moderate, `30°C` max in tight spaces)
     - `k`: `0.048` for **external** layers (`F.Cu`, `B.Cu`), `0.024` for **internal** layers (`In1.Cu`, `In2.Cu` — ~50% capacity due to no air convection)
     - `A`: copper cross-sectional area (`mil^2`)
  2. Solve for required area and width:
     - `A (mil^2) = (I / (k * dT^0.44)) ^ (1 / 0.725)`
     - `Width (mil) = A / (thickness_oz * 1.378)`
     - `Width (mm) = Width (mil) * 0.0254`
  3. Standard copper weights: `0.5 oz = 17.5 um = 0.689 mil` (**typical for 4L internal layers on JLCPCB/PCBWay!**), `1.0 oz = 35 um = 1.378 mil`, `2.0 oz = 70 um = 2.756 mil`.
- **Quick Reference (1 oz external, `dT = 10°C`):**
  - `0.25 mm` (10 mil) -> `0.5 A` | `0.50 mm` (20 mil) -> `1.0 A` | `1.00 mm` (40 mil) -> `1.7 A` | `1.50 mm` (60 mil) -> `2.3 A` | `2.00 mm` (80 mil) -> `2.8 A` | `3.00 mm` (120 mil) -> `3.9 A`.
  - Full tables (external 1 oz, internal 1 oz, external 2 oz, `10°C–45°C` rise) in [ipc-2221-tables.md](ipc-2221-tables.md).
- **Decision & Exceptions:**
  - Apply **2:1 safety derating** (design for 50% of max calculated current) near hot ICs or above `3050 m` altitude (`-10%`).
  - Above **`2.0–3.0 A`**, switch from single traces to **copper pours / planes** and place **parallel vias** (`~1.0–1.5 A` per standard `0.30 mm` drill via).
  - Near fine-pitch `0.4–0.5 mm` QFN/TQFP power pins, keep `POWER` trace width `<= 0.25 mm` for short pin escapes (`rules-003`) and widen immediately into a pour/plane.
- **`prompt2gerber` Mapping:** Set `constraints.json -> net_classes.<POWER_CLASS>.track_width_mm` and `via_diameter_mm` / `via_drill_mm`, or declare high-current rails in `plane_nets`.
