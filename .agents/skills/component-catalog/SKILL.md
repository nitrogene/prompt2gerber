---
name: component-catalog
description: Maintain the prompt2gerber central component database (`data/components/<family>/`, `catalog.json`, `README.md`) and batch-extract new components with footprints and 3D checks.
---

# Component Catalog Maintenance Skill

Use this skill inside the `prompt2gerber` repository when the user asks to:
- **Add a component to the catalog** (register a candidate part with `To Do` status), or
- **Extract the next `X` components from the catalog** (extract the next `X` `To Do` parts into `data/components/<family>/`).

## Commands

Run the catalog helper from the repository root (`D:\Dev\prompt2gerber`):

```powershell
# Add a candidate component as To Do and refresh data/components/README.md
uv run python .agents/skills/component-catalog/scripts/catalog_manager.py add <MPN> --manufacturer "<Mfg>" --family <family>

# List the next X To Do components (with KiCad 10 symbol/footprint matches)
uv run python .agents/skills/component-catalog/scripts/catalog_manager.py next 10

# Regenerate data/components/README.md from catalog.json + data/components/<family>/*.json
uv run python .agents/skills/component-catalog/scripts/catalog_manager.py sync-readme
```

Valid `<family>` slugs:
`mcu-wireless`, `power`, `analog`, `logic`, `drivers-switches`, `comms-interface`, `sensors`, `memory-timing`, `protection-isolation`, `audio-display`.

## Batch Extraction Procedure (Next `X` Components)

For each component returned by `catalog_manager.py next X`:
1. **Verify Datasheet & MPN:** Locate and download/read the official manufacturer PDF datasheet (`datasheet_url`, `datasheet_revision`, `ratings`, `pins`, `schematic_guidelines`, `pcb_guidelines`).
2. **Resolve Footprint & Symbol:**
   - Check KiCad 10 (`prompt2gerber search "<mpn_or_package>" --kind footprints` and `prompt2gerber pins "<Lib:Symbol>"`).
   - If the footprint exists in KiCad 10 or `data/footprints/`, use that exact `Lib:Footprint` identifier.
   - **If absent from KiCad:** create the `.kicad_mod` in `data/footprints/<Lib>.pretty/<Name>.kicad_mod` from the datasheet's mechanical land-pattern drawing, and verify it visually with:
     ```powershell
     uv run python .agents/skills/component-catalog/scripts/catalog_manager.py render-fp <Lib:Name> --out .tmp_fp_preview.png
     ```
     Inspect `.tmp_fp_preview.png` with `read_file` (then delete `.tmp_fp_preview.png` after inspection).
3. **Write Component JSON:** Save to `data/components/<family>/<mpn-slug>.json` with `"family": "<family>"` and `"reviewed_by_human": false` (shown as `IA Extracted` in `README.md`), validated via `ComponentDefinition.model_validate`.
4. **Refresh Directory:** Run `catalog_manager.py sync-readme` to update `data/components/README.md`.
