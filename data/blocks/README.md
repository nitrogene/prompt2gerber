# Reference Circuit Blocks (`data/blocks/`)

This directory stores human-reviewed, pre-placed and pre-routed **reference circuit blocks** (hard macros) using the native **KiCad 10 `.kicad_blocks`** layout format.

Project-local custom blocks or overrides can also be placed inside any initialized workspace under `libs/blocks/<family>.kicad_blocks/<name>.kicad_block/`.

## Directory Structure

```text
data/blocks/
├── catalog.json                             # Lightweight index for fast lookup
├── README.md
└── <family>.kicad_blocks/
    └── <name>.kicad_block/
        ├── block.json                       # KiCad 10 metadata + ports, params, components, nets, variants
        ├── default.kicad_pcb                # Universal 2L+ layout fragment (F.Cu + thru-hole vias)
        └── 4l.kicad_pcb                     # Optional 4L+ layout variant (dense vias / inner power pour)
```

## Available Blocks

| Block ID | Min Layers | Variants | Calculator | KB Rules | Description |
| :--- | :---: | :--- | :--- | :--- | :--- |
| `power/tps54331_buck` | 2L | `default`, `4l` | `tps54331_buck` | `power-004`, `power-005`, `power-007`, `stackup-003` | 3A step-down buck converter (3.5–28V in, 0.8–25V out, 570 kHz) with pre-routed hot-loop and Type II compensation |

## Layer & Stackup Conventions

* **Universal default (`default.kicad_pcb`):** Keep all internal signal/power tracks on `F.Cu` and use through-hole vias (`0.60 mm` pad / `0.30 mm` drill) for `GND`. A single `default.kicad_pcb` then works cleanly on 2L, 4L, and 6L+ boards.
* **Semantic layer roles (`layer_roles`):** Map copper layers in each variant to roles rather than hard-coded layer numbers:
  * `TOP_SIG` → `F.Cu` (or `B.Cu` when placed with `"side": "bottom"`)
  * `BOT_SIG` → `B.Cu` (or `F.Cu` when flipped)
  * `ADJ_GND` / `REF_GND` → ground reference plane adjacent to the mounting side (`B.Cu` on 2L, `In1.Cu` on standard 4L/6L, or custom stackup)
  * `PWR_PLANE` → `In2.Cu` on 4L, `In4.Cu` on 6L
* **Bottom-side flip (`"side": "bottom"`):** When a variant allows `allow_bottom_flip: true`, `prompt2gerber` mirrors component Y coordinates, angles (`(-crot + mrot) % 360` matching KiCad `fp.Flip(pos, False)`), copper tracks, zones, and layer roles automatically.

## Authoring a New Block from KiCad 10

1. Design and DRC-verify the subcircuit in KiCad around local origin `(0, 0)` (usually the main IC center).
2. Save the routed layout fragment as `default.kicad_pcb` inside `data/blocks/<family>.kicad_blocks/<name>.kicad_block/` (or `libs/blocks/` for project-local use).
3. Add `block.json` declaring `id`, `family`, `name`, `description`, `source`, `kb_rules`, `ports`, `params`, `components`, `nets`, optional `keepouts`, and `variants`.
4. Verify with `prompt2gerber blocks show <id>` and `prompt2gerber pcb check <workspace>`.
