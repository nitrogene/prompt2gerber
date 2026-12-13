# Calibrated Reference Boards (`calibration`)

Real boards generated and verified with `prompt2gerber` to calibrate layer-count and routing rules.

## Numbered Calibration Cases

- **`cal-001` — ClimaStick (2-Layer Minimal Sensor Breakout, PASS):**
  - **Requirements:** USB-C 5V -> 3.3V LDO, SHT40 I2C sensor, Qwiic/JST-SH, power LED, `40.0 x 25.0 mm` (`10 cm²`), `jlcpcb`.
  - **Complexity:** `16` components, `8` nets, `>= 0.5 mm` / `0603` passives, no BGA, no high-speed diff pairs -> **2 layers** (`F.Cu`, `B.Cu`).
  - **Outcome:** ERC `0` violations, DRC `0` violations / `0` unconnected, `170.28 mm` routed length, `22` total vias (`2` routed + stitching).
- **`cal-002` — OpenHVAC (4-Layer ESP32 Zigbee Controller, PASS):**
  - **Requirements:** ESP32 Zigbee module, 12V -> 5V buck + 3.3V LDO, USB-C (`USB_D+`/`USB_D-`), JST-XH, `54.102 x 42.291 mm` (`22.9 cm²`).
  - **Complexity:** `53` components, `28` nets, `USB` diff pair, buck hot-loop, RF antenna keepout -> **4 layers** (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`).
  - **Outcome:** ERC `0` violations, DRC `0` violations / `0` unconnected, `1247.24 mm` routed length, `85` total vias (`46` routed), `0.94 mm` USB skew.
- **`cal-003` — Retro6502-HDMI (4-Layer 6502 + Lattice ECP5 + RP2040 Computer, Calibration Lesson):**
  - **Requirements:** `W65C02S` (TQFP-44), `LFE5U-25F` FPGA, `RP2040` (QFN-56, `0.4 mm` pitch), 512 KB SRAM, SPI Flash, microSD, HDMI Type-A (4 TMDS pairs), dual USB-C, `100.0 x 75.0 mm` (`75 cm²`), `jlcpcb`.
  - **Lessons Learned:**
    1. Selecting `BG381` (`381`-ball BGA) on 4 layers failed (`184` unrouted on FPGA alone) — switching to `LFE5U-25F-6TN144I` (`TQFP-144`, `0.5 mm` pitch) dropped `congestion` to `0` (`141` nets routed in `820 s`).
    2. Setting `POWER` track width to `0.4 mm` blocked `0.4 mm`-pitch `RP2040` pins; keeping `default` at `0.15/0.127 mm` and `POWER <= 0.25 mm` resolved pin blocks (`blocked` dropped from `87` to `3`).
    3. Restricting all 4 HDMI TMDS pairs to `F.Cu` only (`layers: ["F.Cu"]`) blocked 3 pairs around `TQFP-144`; allowing `["F.Cu", "B.Cu"]` or careful anchor orientation is required.
    4. Skipping `GND` in FastRoute (`--router.autorouter.ignore_net_classes`) must only activate when `pre_fanout.skipped_pads == 0` so no SMD `GND` pads are left unconnected.
