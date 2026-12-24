# Knowledge Base Sources & Rule Provenance (`sources.md`)

All rules in `data/knowledge/` are curated from the following primary repositories and industry standards.

## Source Repositories

1. **`pcb-design`** — <https://github.com/WindyPro-rourou/pcb-design/tree/main/references>
2. **`codeyourpcb`** — <https://github.com/szymontex/codeyourpcb/tree/main/docs/pcb-knowledge>
3. **`pcbparts-mcp`** — <https://github.com/Averyy/pcbparts-mcp/tree/main/data/design-rules>

## Rule-to-Source Mapping

| Rule ID | Source URL | Standard / Revision |
|---|---|---|
| `rules-001` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/ipc-standards.md> | IPC-2221B Table 6-1 |
| `rules-002` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/manufacturer-capabilities.md> | JLCPCB / PCBWay / OSHPark Capabilities |
| `rules-003` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/dfm.md> | `prompt2gerber` Calibration (`cal-003`) & DFM |
| `rules-004` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/holes-lands-vias.md> | IPC-2221B §9 (Tables 9-1, 9-2) |
| `rules-005` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/holes-lands-vias.md> | IPC-2221B §9 / IPC-6012 |
| `rules-006` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/holes-lands-vias.md> | IPC-2221B Tables 9-4, 9-5 |
| `rules-007` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/thermal-management.md> | IPC-2221B §6.2 / IPC-2152 |
| `stackup-001` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/stackup-impedance.md> | IPC-2221B §6.4 & `prompt2gerber` Calibration |
| `stackup-002` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/stackup-impedance.md> | IPC-2221 Empirical Pin-Density Heuristic |
| `stackup-003` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/stackup-impedance.md> | IPC-2221B §6.4 / IPC-D-317 |
| `stackup-004` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/stackup-impedance.md> | IPC-D-317 / IPC-D-330 |
| `stackup-005` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/stackup-impedance.md> | IPC-D-317 / IPC-2141 |
| `bga-001` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/trace-geometry.md> | Industry BGA Escape Heuristic |
| `bga-002` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/trace-geometry.md> | IPC-7093 / Standard Dog-Bone Fanout |
| `bga-003` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/trace-geometry.md> | IPC-2226 (HDI) |
| `bga-004` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/trace-geometry.md> | `prompt2gerber` Pre-Fanout & Autorouter Order |
| `bga-005` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/pcb-layout.md> | `prompt2gerber` Calibration (`cal-003`) |
| `power-001` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/power/decoupling.md> | AVX ESL Tables / PDN App Notes |
| `power-002` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/power/decoupling.md> | BGA PDN Decoupling Guidelines |
| `power-003` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/power/decoupling.md> | Wurth ANP098a / Plane Inductance Guidelines |
| `power-004` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/power/switching.md> | TI / ADI SMPS Layout Guidelines |
| `power-005` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/thermal-management.md> | IPC-7093 / QFN Thermal Via Guidelines |
| `power-006` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/thermal-management.md> | IPC-2221B §6.2 / IPC-9592B |
| `power-007` | <https://www.ti.com/lit/ds/symlink/tps54331.pdf> | TI SLVS839H (Eq. 16-28) |
| `si-001` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/signal-integrity.md> | Henry Ott EMC / Return-Path Continuity |
| `si-002` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/trace-geometry.md> | USB-IF / HDMI / IPC-2141 |
| `si-003` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/signal-integrity.md> | USB 2.0 / HDMI TMDS Skew Budgets |
| `si-004` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/signal-integrity.md> | 3W Crosstalk Rule (Ott / Bogatin) |
| `si-005` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/pcb-layout.md> | Reference Transition Return-Via Rule |
| `si-006` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/stackup-impedance.md> | Via Fence / `lambda/10` Stitching Rule |
| `dfm-001` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/manufacturing-dfm.md> | IPC-2221 / Fab Edge Clearance |
| `dfm-002` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/assembly-dfa.md> | IPC-7351B Courtyard Margin |
| `dfm-003` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/manufacturing-dfm.md> | Fine-Pitch Solder Mask Dam DFM |
| `dfm-004` | <https://github.com/WindyPro-rourou/pcb-design/blob/main/references/manufacturing-dfm.md> | Mechanical PTH/NPTH Annotation |
| `dfm-005` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/assembly-dfa.md> | Single-Sided vs. Double-Sided Reflow DFA |
| `dfm-006` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/dfm.md> | `prompt2gerber` Hardware Bring-Up Standard |
| `if-001` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/interfaces/usb.md> | USB Type-C Spec §4.5.1, §4.11.1 |
| `if-002` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/protection/esd.md> | IEC 61000-4-2 / TI ESD Guidelines |
| `if-003` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/interfaces/usb.md> | USB-C VBUS / CC 20 V Fault Tolerance |
| `if-004` | <https://github.com/szymontex/codeyourpcb/blob/main/docs/pcb-knowledge/signal-integrity.md> | HDMI TMDS & `prompt2gerber` Calibration (`cal-003`) |
| `if-005` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/interfaces/i2c.md> | NXP UM10204 I2C-Bus Spec |
| `if-006` | <https://github.com/Averyy/pcbparts-mcp/blob/main/data/design-rules/rules/guides/emc.md> | RF Module Antenna Keepout Guidelines |
| `if-007` | <https://www.semtech.com/products/wireless-rf/lora-connect/sx1262> | Semtech SX1262 / AN1200.40 Discrete RF Layout Guidelines |
| `cal-001` | `docs/prompt-examples.md` (`ClimaStick`) | `prompt2gerber` Verified Build |
| `cal-002` | `docs/prompt-examples.md` (`OpenHVAC`) | `prompt2gerber` Verified Build |
| `cal-003` | `docs/prompt-examples.md` (`Retro6502-HDMI`) | `prompt2gerber` Calibration Run |
