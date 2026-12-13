# BGA Escape & Fanout Guidelines (`bga-fanout`)

Self-contained rules for BGA/QFN escape routing, via fanout geometry, and autorouter plane-skipping safety.

---

## `bga-001` — BGA Escape Rows per Signal Layer

- **Context / Why:** Through-hole vias consume routing channels on every layer they pass through. Escaping deep BGA rows requires enough signal layers so inner balls do not get trapped behind outer-row vias.
- **Rule & Thresholds:**
  - Budget **1 to 2 BGA perimeter rows per dedicated signal layer**:
    - Outer 2 rows can typically escape on `F.Cu` (`L1`) without vias (or 1st row direct + 2nd row dog-bone).
    - Each deeper pair of signal rows requires an additional signal layer (`B.Cu`, `In2.Cu`, etc.).
  - A standard **4-layer** board (`F.Cu/In1.Cu(GND)/In2.Cu(PWR)/B.Cu`) has only **2 signal layers** and reliably escapes BGAs up to **`<= 144` balls** (`0.8 mm` pitch).
  - A **`>= 200`-ball BGA** (e.g., `BG256` or `BG381`, `20x20` = 10 rows per side) requires **6+ layers** (4+ signal layers) or switching to a `TQFP-144` / `QFN` package.
- **Decision & Exceptions:** Unconnected (`NC`) or depopulated center balls do not count toward escape rows; check the actual pinout matrix before forcing 6 layers.
- **`prompt2gerber` Mapping:** Checked by `migration_audit.py` (`layer_count_vs_package_density`) and `agent_instructions.md.tmpl`.

---

## `bga-002` — Dog-Bone Fanout (`>= 0.8 mm` Pitch)

- **Context / Why:** Placing a via directly inside a solder pad wicks solder away during reflow unless filled and capped (VIPPO, expensive). Standard `>= 0.8 mm` BGAs leave enough diagonal space between pads for an adjacent via.
- **Rule & Geometry:**
  - Route a short diagonal stub from the pad center to an adjacent through-hole via (`pad -> short trace -> via`).
  - Minimum center-to-center via offset from pad: `offset >= pad_radius + min_clearance + via_radius` (typically `0.50–0.65 mm` for `0.45–0.50 mm` via on `0.8 mm` pitch).
  - Keep dog-bone stubs as short as possible (`<= 1.0 mm`) and locked before autorouting so the router starts with open channels.
- **Decision & Exceptions:** Large exposed thermal pads (`EPAD`) on QFNs use direct via-in-pad (`bga-004`).
- **`prompt2gerber` Mapping:** Implemented in `engines/fanout.py` (`compute_pre_fanout`) using cardinal and diagonal escape probes (`0.0, 0.25, 0.50, 0.85 mm`).

---

## `bga-003` — Fine-Pitch BGA (`<= 0.5 mm` Pitch) HDI Requirement

- **Context / Why:** At `<= 0.5 mm` ball pitch, diagonal center-to-center spacing is `~0.707 mm` with `~0.25–0.30 mm` pads, leaving `~0.40 mm` between pads — physically too small for a `0.30 mm` mechanical drill + `0.45 mm` via pad.
- **Rule & Thresholds:**
  - `<= 0.5 mm` pitch BGAs require **HDI** (`<= 0.15 mm` laser microvias or filled/capped via-in-pad) and verified solder-mask dam capability (`dfm-003`).
  - Do **not** attempt `<= 0.5 mm` BGAs with standard through-hole `0.30 mm` drill rules.
- **`prompt2gerber` Mapping:** `agent_instructions.md.tmpl` requires warning the user and proposing a `TQFP/QFN` or `>= 0.8 mm` BGA alternative when a `<= 0.5 mm` BGA is encountered.

---

## `bga-004` — Deterministic Fanout Priority Order

- **Context / Why:** If signal traces route first around a dense QFN/BGA, they block `GND` and power pads from reaching internal planes, forcing long inductive ground loops or unroutable islands.
- **Rule & Order:**
  1. **Power & Ground first:** Drop via-in-pad on large exposed thermal pads (`min(w, h) >= via_diameter + 0.2 mm`) and short locked dog-bone stubs + vias on SMD `plane_nets` pads (`GND`), prioritizing fine-pitch (`>= 12` pads or `<= 0.85 mm` pitch) packages.
  2. **Outer signal ring:** Escape directly on `F.Cu` without vias.
  3. **Inner signal rings:** Fan out via dog-bone vias to inner/bottom signal layers.
- **`prompt2gerber` Mapping:** `engines/fanout.py` runs step 1 deterministically before DSN export, and `FastRouteRunner` enables `--router.fanout.enabled=true` when any component has `>= 16` pads.

---

## `bga-005` — Pre-Fanout Safety Guard on 4+ Layer `GND` Skipping

- **Context / Why:** Telling FastRoute to ignore `GND` (`--router.autorouter.ignore_net_classes`) on 4+ layer boards speeds up routing and frees `F.Cu` channels **only if** every SMD `GND` pad already has a via into the internal `In1.Cu` ground plane. Any pad skipped by pre-fanout would otherwise remain unconnected in KiCad DRC.
- **Rule & Guard:**
  - Enable `ignore_net_classes` for `GND` **only** when:
    1. `board.layers >= 4` and `plane_nets` is non-empty (`In1.Cu` solid `GND` plane exists), **AND**
    2. `pre_fanout.skipped_pads == 0` (every SMD `GND` pad is connected to the plane via a locked stub+via).
  - Never skip `GND` on 2-layer boards (where signal traces on `B.Cu` can split the ground pour into isolated islands).
- **`prompt2gerber` Mapping:** Enforced in `pipeline2.py` (`fanout_plan.skipped_pads == 0`) and `router.py` (`resolve_ignored_gnd_dsn_classes`).
