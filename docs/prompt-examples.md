# Effective Prompt Examples

When working with `prompt2gerber` (either via an IDE agent after `prompt2gerber --init` or via `prompt2gerber generate`), the best prompts focus on **functional intent, reliability goals, target PCB fabricator (`jlcpcb`, `pcbway`, or `oshpark`), and mechanical constraints** — leaving low-level electrical details (CC resistors, level shifting, decoupling, compensation values, ESD/TVS selection) for the LLM to derive from the reference design and component datasheets.

> **Tip:** You do **not** need to repeat the build workflow (`datasheet-extract`, `prompt2gerber pins`, `sch build`, `pcb build`) in your prompt; the generated workspace agent instructions (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursor/rules/`) already enforce it. Replace `--agent antigravity` below with your preferred agent (`antigravity`, `claude`, `codex`, `copilot`, or `cursor`).

## Difficulty Progression (Levels 1–10)

The ladder below progresses from a 3-component 2-layer breakout to a 6-layer BGA + RF stress test. Examples marked **Verified** include measured build metrics and 3D renders from real runs; the remaining levels are progressive prompts and boundary benchmarks.

| Level | Example | Status | Layers | Nets (approx.) | Focus & Demonstrated Capabilities |
| :---: | :--- | :---: | :---: | :---: | :--- |
| 1 | [LedBreakout](#level-1--ledbreakout-minimal-led-breakout-verified) | **Verified** | 2 | 3 | End-to-end pipeline, trivial placement, fast turnaround (`0.2 s` route) |
| 2 | [ClimaStick](#level-2--climastick-2-layer-i2c-sensor-breakout-verified) | **Verified** | 2 | 8 | Component selection, edge connector, fabricator profile |
| 3 | [MotorDriver](#level-3--motordriver-2-layer-dc-motor-driver-verified) | **Verified** | 2 | 9 | High-current trace widths, thermal vias, logic/power separation (`0.9 s` route) |
| 4 | [RP2040Board](#level-4--rp2040board-4-layer-rp2040-usb-microcontroller-verified) | **Verified** | 4 | 24 | QFN-56 fanout, USB 1.1 diff pair, crystal, 3.3V regulation (`57.7 s` route) |
| 5 | [OpenHVAC](#level-5--openhvac-variant-of-an-existing-open-hardware-pcb-verified) | **Verified** | 4 | 28 | Open-hardware mechanical reuse (`outline_polygon_mm`, anchors) |
| 6 | [LoRaNode](#level-6--loranode-battery-powered-lora-sensor-node-verified) | **Verified** | 4 | 24 | RF antenna keep-out, dual power rails, current-sense jumper (`3.5 s` route) |
| 7 | [UsbAudio](#level-7--usbaudio-mixed-signal-usb-audio-interface-verified) | **Verified** | 4 | 53 | Mixed-signal A/D separation, I2S routing, clock isolation (`140.8 s` route) |
| 8 | [Retro6502-HDMI](#level-8--retro6502-hdmi-8-bit-6502--ecp5-computer-verified) | **Verified** | 4 | 140 | Multi-IC parallel buses, HDMI TMDS, multi-group length matching |
| 9 | [IndustrialEth](#level-9--industrialeth-4-layer-industrial-ethernet-verified) | **Verified** | 4 | 51 | Critical 50 MHz RMII clock, RJ45 magnetics, dual-buck 24V input (`215.5 s` route) |
| 10 | [BgaRfBenchmark](#level-10--bgarfbenchmark-beyond-current-limits-bga--rf-6-layers-benchmark) | Benchmark (Observed) | 6 | 68 | Boundary test: 0.4 mm BGA (`csfBGA285`), `jlcpcb-hdi`, controlled impedance (`1 unrouted` / `1215.5 s`) |

---

## Level 1 — LedBreakout: Minimal LED Breakout (**Verified**)

Demonstrates the full pipeline in minimal time with trivial placement and clean ERC/DRC on the first attempt.

**Initialize workspace:**
```bash
prompt2gerber --init LedBreakout --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Create a 2-layer LED breakout (20 x 15 mm, no mounting holes) targeted for JLCPCB fabrication:
a single WS2812B RGB LED, a 100 nF decoupling capacitor, and pin headers for 5V, GND, and DIN.
```

### Generated BOM & PCB

- **Board:** `20.0 × 15.0 mm`, 2 layers (`F.Cu`, `B.Cu`), `jlcpcb` fabricator profile
- **BOM / Netlist:** `5` components (`WS2812B`, `100 nF` decoupling, `1×03` pin header, `TP_5V`, `TP_GND`), `3` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors · KiCad DRC `0` violations, `0` unconnected
- **Routing:** `100% routed` (`2` passes, `0.2 s`), `HPWL=18.48 mm`, `2` GND stitching vias, `8` Gerber files + `1` drill file

---

## Level 2 — ClimaStick: 2-Layer I2C Sensor Breakout (**Verified**)

Ideal for simple, low-pin-count boards with agent-selected supporting components (sensor, LDO, edge connector):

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
- **Verification:** KiCad ERC `0` errors · KiCad DRC `0` violations, `0` unconnected
- **Routing Metrology:** `22` total PCB vias (`2` routed + pre-fanout/stitching), `129` copper segments, `170.28 mm` total trace length

| Top View | Bottom View |
| :---: | :---: |
| ![ClimaStick 3D Top](assets/climastick-3d.png) | ![ClimaStick 3D Bottom](assets/climastick-3d-bottom.png) |

---

## Level 3 — MotorDriver: 2-Layer DC Motor Driver (**Verified**)

Demonstrates power-trace width constraints (`1.5 mm` motor power), thermal vias under the `DRV8871` power pad, and fabricator current rules. *Known limit:* no real thermal simulation is performed.

**Initialize workspace:**
```bash
prompt2gerber --init MotorDriver --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 2-layer brushed DC motor driver board (45 x 30 mm, M3 mounting holes in the corners)
targeted for JLCPCB fabrication, using a DRV8871 H-bridge driver rated for 3.6A continuous,
an AMS1117-5.0 regulator for logic, screw terminal blocks for motor and power input,
and a 2-pin JST-PH connector for the control signal.
Widen the motor power traces to at least 1.5 mm and add thermal vias under the DRV8871 power pad.
Anchor the screw terminals on one edge.
```

### Generated BOM & PCB

- **Board:** `45.0 × 30.0 mm`, 2 layers (`F.Cu`, `B.Cu`), `jlcpcb` fabricator profile
- **BOM / Netlist:** `16` components (`DRV8871DDA`, `AMS1117-5.0`, 2× `MKDS-1,5-2-5.08`, `JST-PH`, passives, test points), `9` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors · KiCad DRC `0` violations, `0` unconnected
- **Routing:** `100% routed` (`2` passes, `0.9 s`), `HPWL=154.78 mm`, `10` GND stitching vias, `8` Gerber files + `1` drill file

---

## Level 4 — RP2040Board: 4-Layer RP2040 USB Microcontroller (**Verified**)

Demonstrates a 4-layer stackup, QFN-56 fanout, USB 1.1 differential-pair routing, crystal placement, and 3.3V power distribution.

**Initialize workspace:**
```bash
prompt2gerber --init RP2040Board --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer RP2040 microcontroller board (55 x 35 mm, M2.5 mounting holes in the corners)
targeted for JLCPCB fabrication, with:
- RP2040 (QFN-56) with a 12 MHz crystal and 32 Mbit QSPI flash (W25Q32),
- one USB-C connector for power and USB data (USB 1.1 differential pair),
- a 3.3V regulator from 5V USB input, with proper decoupling,
- a SWD debug header and a BOOTSEL button.
Anchor only the USB-C connector on the bottom edge.
Keep the USB differential pair as short as possible.
```

### Generated BOM & PCB

- **Board:** `55.0 × 35.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile
- **BOM / Netlist:** `39` components (`RP2040` QFN-56, `W25Q32` QSPI flash, 12 MHz crystal, 3.3V regulator, USB-C, SWD header, `BOOTSEL`, passives), `24` nets (`100% routed`)
- **Verification:** KiCad DRC `0` violations, `0` unconnected
- **Routing:** `100% routed` (`19` passes, `57.7 s`, `multi_start=2` on attempt 1), `HPWL=445.85 mm`, `15` GND stitching vias, `90.5 s` total `pcb build` time

---

## Level 5 — OpenHVAC: Variant of an Existing Open-Hardware PCB (**Verified**)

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

## Level 6 — LoRaNode: Battery-Powered LoRa Sensor Node (**Verified**)

Demonstrates RF module antenna keep-out zones, battery/LDO power rails, current measurement jumper, and back-side prototyping pads.

**Initialize workspace:**
```bash
prompt2gerber --init LoRaNode --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer battery-powered LoRa sensor node (60 x 35 mm, M2.5 mounting holes in the corners)
targeted for JLCPCB fabrication, with:
- a Seeed/RFM95W LoRa module or an EByte E22 module (pick the most available),
- an STM32L071 low-power MCU,
- a CR123A or 2x AAA battery holder, a MCP1700 3.3V LDO, and a current-measurement jumper
  (3-pad footprint with 0-ohm shunt) on the battery line,
- a SWD programming header, a reset button, and a status LED,
- a small prototyping area on B.Cu (grid of 2.54 mm pads via a standard pin-header footprint) for user soldering.
Anchor only the battery holder on one edge and the LoRa module with its antenna
sticking out of the board edge, with a keep-out zone around the antenna.
```

### Generated BOM & PCB

- **Board:** `60.0 × 35.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M2.5 corner mounting holes
- **BOM / Netlist:** `26` components (`STM32L071KBT6` LQFP-32, `RFM95W-868S2`, `MCP1700T-3302E/TT`, `CR123A` battery holder, `SW868-TH13` edge antenna, `I_MEAS` 3-pad jumper + `0R` shunt, `PROTO_2x4` grid, SWD header), `24` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`4` warnings) · KiCad DRC `0` violations, `0` unconnected
- **Routing & Metrics:** `100% routed` (`6` passes, `3.5 s` FastRoute, `44.5 s` total build: `15.2 s` sch/ERC + `29.4 s` PCB), `HPWL=593.83 mm`, `15` GND stitching vias, `10` Gerber files + `1` drill file

---

## Level 7 — UsbAudio: Mixed-Signal USB Audio Interface (**Verified**)

Demonstrates mixed-signal placement/routing intentions (analog audio, I2S, USB data, separated clocks). *Known limit:* analog isolation and return-path intentions are routing/placement conventions — no SPICE or SI simulation is performed.

**Initialize workspace:**
```bash
prompt2gerber --init UsbAudio --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer USB audio interface board (75 x 50 mm, M3 mounting holes in the corners)
targeted for JLCPCB fabrication, with:
- an XMOS XU208 (QFN-64) USB audio 2.0 controller,
- an ES9023 or PCM5102A stereo DAC with 3.5 mm headphone jack and TPA6132 headphone amplifier,
- an I2S bus between XMOS and DAC routed away from the USB differential pair and the clocks,
- a 24.576 MHz master clock for the DAC, separate from the XMOS clock,
- one USB-C connector for power and audio streaming.
Anchor only the USB-C connector and the headphone jack on the edges.
Keep the analog audio traces on the inner layer adjacent to a ground plane,
and keep them away from digital return paths.
```

### Generated BOM & PCB

- **Board:** `75.0 × 50.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M3 corner mounting holes
- **BOM / Netlist:** `83` components (`XMOS XU208`, `PCM5102A` DAC, `TPA6132A2RTE` headphone amp, 24.576 MHz master clock, QSPI flash, USB-C + `USBLC6-2SC6` ESD, 3.5 mm jack, 3.3V/1.0V regulation), `53` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`2` warnings) · KiCad DRC `0` violations, `0` unconnected
- **Routing & Metrics:** `100% routed` (`18` passes, `140.8 s` FastRoute, `185.2 s` `pcb build` + `17.2 s` `sch build`), `HPWL=1522.52 mm`, `24` GND stitching vias, 4 multi-angle 3D PNG renders (`render_top/bottom/iso_front/iso_back.png`)

---

## Level 8 — Retro6502-HDMI: 8-Bit 6502 + ECP5 Computer (**Verified**)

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

---

## Level 9 — IndustrialEth: 4-Layer Industrial Ethernet (**Verified**)

Demonstrates critical 50 MHz RMII clock routing, integrated RJ45 magnetics with chassis ground termination, 24V industrial input protection with dual cascaded buck stages, and CAN/RS485 interfaces. *Known limit:* chassis-ground isolation and safety spacing are placement conventions, not creepage/clearance certification.

**Initialize workspace:**
```bash
prompt2gerber --init IndustrialEth --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer industrial Ethernet sensor board (90 x 60 mm, M3 mounting holes in the corners)
targeted for JLCPCB fabrication, with:
- an STM32F407 (LQFP-100) with an LAN8720A Ethernet PHY in RMII mode,
- an RJ45 jack with integrated magnetics (and separate 75-ohm termination to chassis ground
  through a 1nF/2kV cap),
- a 50 MHz oscillator for RMII reference clock, routed with minimal length to both PHY and MCU,
- a 24V industrial input protected by an in-line TVS diode and a reverse-polarity MOSFET,
  with two cascaded buck regulators (24V -> 5V buck and 5V -> 3.3V buck),
- a CAN transceiver (TJA1051) with in-line ESD protection and a 4-pin screw terminal,
- an RS485 transceiver with in-line ESD protection and a second screw terminal.
Anchor only the RJ45 jack and both screw terminals on the board edges.
Keep both switching buck stages physically separated from the 50 MHz oscillator and Ethernet PHY,
and keep the RMII clock and bus traces shorter than 25 mm.
```

### Generated BOM & PCB

- **Board:** `90.0 × 60.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile
- **BOM / Netlist:** `73` components (`STM32F407` LQFP-100, `LAN8720A` QFN-24, `RJ45` magnetics, 50 MHz oscillator, dual 24V→5V→3.3V buck stages, `TJA1051` CAN, RS485, TVS/ESD), `51` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`18` passes, `215.5 s`, `278.9 s` total build), `HPWL=1460.9 mm`, `38` GND stitching vias, `ESD in-line=PASS`, `max_smps_loop=9.96 nH`, `10` Gerber files + `1` drill file

---

## Level 10 — BgaRfBenchmark: Beyond Current Limits: BGA + RF (6 Layers, Benchmark)

Stress-tests the current boundaries of `prompt2gerber`: 0.4 mm pitch BGA fanout, controlled-impedance stackup declarations, split analog/digital ground intentions, and maximum autorouter runtime.

**Initialize workspace:**
```bash
prompt2gerber --init BgaRfBenchmark --agent antigravity --fab jlcpcb-hdi
```

**Agent prompt:**
```text
Design a 6-layer mixed-signal board (80 x 60 mm, M3 mounting holes in the corners)
targeted for JLCPCB 6-layer HDI fabrication (JLC06161H-3313 stackup, jlcpcb-hdi profile), combining:
- an ESP32-S3-WROOM-1-N8R8 WiFi module with keep-out and antenna clearance zones,
- a 0.4mm-pitch BGA (LFE5U-12F-6MG285C, csfBGA285) FPGA for high-speed interfaces,
- an AD9226 12-bit 32MSPS ADC front-end with an input attenuator and anti-aliasing filter,
  on an isolated analog ground section connected at a single point,
- a 100 MHz sine clock source with series termination routed away from digital buses,
- one USB-C for power and programming.
Anchor only the USB-C and the antenna edge of the module.
Use 6-layer stackup with dedicated GND and power planes and controlled 50-ohm single-ended /
90-ohm differential impedance on the high-speed nets.
```

**Expected limits:**
- **0.4 mm BGA dog-bone fanout:** planned (`data/knowledge/bga-fanout/`), but dense inner rows may leave `unrouted_items` and trigger the `--diagnose` retry loop.
- **Controlled impedance:** stackup requirements are declared for the fabricator rather than solved by an integrated field solver.
- **Analog/digital isolation:** placement-level separation only; split ground planes are not EM-simulated.
- **Build time:** worst-case benchmark for FastRoute adaptive `multi_start` and retry budget escalation.

### Observed Benchmark Run (`sandbox/BgaRfBenchmark`)

- **Board:** `80.0 × 60.0 mm`, 6 layers, `jlcpcb-hdi` profile, `91` components (`LFE5U-12F-6MG285C` `csfBGA285`, `ESP32-S3-WROOM-1`, `AD9226`, `USB-C`), `68` nets
- **Placement:** `HPWL=2483.4 mm`, `overlaps=0` (`32.7 s` across 3 attempts)
- **Routing & DRC (boundary hit):** `Partial routing: 1 unrouted` (`GND` on `U_FPGA` inner pad `T5`), `271.9 s` best attempt (`1136.9 s` FastRoute total, `1215.5 s` `pcb build`), `23` GND stitching vias, KiCad DRC `5` violations / `1` unconnected (`4` multi-angle 3D PNG renders generated; caught missing NPTH drills from `board.mounting_holes`, subsequently fixed in `pcb_adapter.py`)
