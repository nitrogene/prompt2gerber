# Effective Prompt Examples

When working with `prompt2gerber` (either via an IDE agent after `prompt2gerber --init` or via `prompt2gerber generate`), the best prompts focus on **functional intent, reliability goals, target PCB fabricator (`jlcpcb`, `pcbway`, or `oshpark`), and mechanical constraints** — leaving low-level electrical details (CC resistors, level shifting, decoupling, compensation values, ESD/TVS selection) for the LLM to derive from the reference design and component datasheets.

> **Tip:** You do **not** need to repeat the build workflow (`datasheet-extract`, `prompt2gerber pins`, `sch build`, `pcb build`) in your prompt; the generated workspace agent instructions (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursor/rules/`) already enforce it. Replace `--agent antigravity` below with your preferred agent (`antigravity`, `claude`, `codex`, `copilot`, or `cursor`).

---

## 1. OpenHVAC: Variant of an Existing Open-Hardware PCB (4-Layer Zigbee Controller)

Ideal when adapting an existing KiCad/EasyEDA board to a new MCU/radio while keeping mechanical enclosure compatibility:

**Initialize workspace:**
```bash
prompt2gerber --init OpenHVAC --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
I want a hardened 4-layer version of the Forhorse v2 PCB (https://github.com/devildant/acw02_esphome, docs/version_Forhorse.md and PCB/ folder) targeted for JLCPCB fabrication, replacing the Wi-Fi module with a Zigbee-capable ESP32, and keeping only the JST XH AC connector and USB-C.

Match the exact mechanical layout of the Forhorse PCB: same board outline (outline_polygon_mm), same mounting holes, and anchor only USB-C, JST XH, BOOT/RST buttons, and the ESP32 (antenna protruding downward) — leave all other components unanchored for the automated placer.
```

### Generated BOM & PCB

- **Board:** `54.102 × 42.291 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`)
- **BOM / Netlist:** `53` components, `28` nets (`100% routed`)
- **Verification:** KiCad ERC `0` violations · KiCad DRC `0` violations, `0` unconnected
- **Routing Metrology:** `85` total PCB vias (`46` routed + pre-fanout/stitching), `547` copper segments, `1247.24 mm` total trace length, `0.94 mm` `USB_D+` / `USB_D-` skew

| Top View | Bottom View |
| :---: | :---: |
| ![OpenHVAC 3D Top](assets/openhvac-3d.png) | ![OpenHVAC 3D Bottom](assets/openhvac-3d-bottom.png) |

---

## 2. ClimaStick: Minimal 2-Layer Sensor Breakout

Ideal for simple, low-pin-count boards:

**Initialize workspace:**
```bash
prompt2gerber --init ClimaStick --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Create a compact 2-layer USB-C I2C temperature and humidity sensor breakout (40 x 25 mm, M2.5 mounting holes in the corners) targeted for JLCPCB fabrication, based on an SHT40 sensor, with a Qwiic/STEMMA QT JST-SH connector, a 3.3V regulator, and a power LED.
```

### Generated BOM & PCB

- **Board:** `40.0 × 25.0 mm`, 2 layers (`F.Cu`, `B.Cu`), `jlcpcb` fabricator profile
- **BOM / Netlist:** `16` components, `8` nets (`100% routed`)
- **Verification:** KiCad ERC `0` violations · KiCad DRC `0` violations, `0` unconnected
- **Routing Metrology:** `22` total PCB vias (`2` routed + pre-fanout/stitching), `129` copper segments, `170.28 mm` total trace length

| Top View | Bottom View |
| :---: | :---: |
| ![ClimaStick 3D Top](assets/climastick-3d.png) | ![ClimaStick 3D Bottom](assets/climastick-3d-bottom.png) |

---

## 3. Retro6502-HDMI: 8-Bit 6502 + Lattice ECP5 Computer (4-Layer High-Speed PCB)

Ideal for complex multi-IC digital boards with high-speed differential pairs (HDMI TMDS) and parallel CPU/FPGA/SRAM buses:

**Initialize workspace:**
```bash
prompt2gerber --init Retro6502-HDMI --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer 8-bit retro computer PCB (100 x 75 mm, M3 mounting holes in the corners) targeted for JLCPCB fabrication, combining a W65C02S CPU and a Lattice ECP5 FPGA (LFE5U-25F or LFE5U-45F) in native 3.3V logic (no level shifters) so it can run classic 6502 systems (Oric Atmos, Apple II, NES) and soft-CPU cores.

Include:
- W65C02S connected directly to the ECP5 (full 16-bit address bus, 8-bit data bus, and all control signals including BE, RDY, PHI2, SYNC, IRQB, NMIB, and RESB so the FPGA can tri-state the CPU for DMA boot or soft-core mode) plus a 3.3V asynchronous SRAM (512 KB) for main/video memory.
- Shared SPI NOR Flash storing both the ECP5 bitstream and the 6502 boot ROM, plus a microSD card slot (SPI) for mass storage.
- A full-size HDMI Type-A output driven by the ECP5 TMDS differential pairs (video + embedded HDMI audio, no analog audio jack).
- An RP2040 bridge with two USB-C ports: one USB-C for 5V power/programming/UART (allowing USB flashing of the shared SPI Flash/FPGA) and one USB-C Host port for USB HID keyboard/mouse/gamepad, plus a fallback JTAG header.
- Anchor only the edge connectors (2x USB-C, HDMI, microSD).
```

### Generated BOM & PCB

- **Board:** `100.0 × 75.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile
- **BOM / Netlist:** `115` components (`W65C02S` LQFP-44, `LFE5U-25F` TQFP-144, `RP2040` QFN-56, 512 KB SRAM, SPI Flash, HDMI, microSD, 2× USB-C), `140` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors · KiCad DRC `0` violations, `0` unconnected
- **Routing Metrology:** `413` total PCB vias (`259` routed + pre-fanout/stitching), `2614` copper segments, `5651.19 mm` total trace length
- **Differential Pairs Skew:** `TMDS_CLK` `2.09 mm`, `TMDS_D0` `0.05 mm`, `TMDS_D1` `0.10 mm`, `TMDS_D2` `0.10 mm`, `USB_PROG` `2.95 mm`, `USB_HOST` `7.75 mm`

| Top View | Bottom View |
| :---: | :---: |
| ![Retro6502-HDMI 3D Top](assets/retro6502-hdmi-3d.png) | ![Retro6502-HDMI 3D Bottom](assets/retro6502-hdmi-3d-bottom.png) |
