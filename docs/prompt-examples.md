# Effective Prompt Examples

When working with `prompt2gerber` (either via an IDE agent after `prompt2gerber --init` or via `prompt2gerber generate`), the best prompts focus on **functional intent, reliability goals, target PCB fabricator (`jlcpcb`, `pcbway`, or `oshpark`), and mechanical constraints** — leaving low-level electrical details (CC resistors, level shifting, decoupling, compensation values, ESD/TVS selection) for the LLM to derive from the reference design and component datasheets.

> **Tip:** You do **not** need to repeat the build workflow (`datasheet-extract`, `prompt2gerber pins`, `sch build`, `pcb build`) in your prompt; the generated workspace agent instructions (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursor/rules/`) already enforce it. Replace `--agent antigravity` below with your preferred agent (`antigravity`, `claude`, `codex`, `copilot`, or `cursor`).

## Benchmark Environment

All observed metrics, timings, and 3D renders below were recorded on:

- **CPU:** Intel Core i7-6700HQ (4 cores / 8 threads @ 2.60 GHz)
- **RAM:** 32 GB (31.9 GB usable)
- **OS:** Microsoft Windows 10 Pro (`10.0.19045`)
- **Toolchain:** `prompt2gerber 0.1.14`, `KiCad 10.0.8`, `FastRoute v0.2.0`

## Difficulty Progression (Levels 1–10)

The ladder below progresses from a 3-component 2-layer breakout to a 6-layer BGA + RF stress test. Examples marked **Verified** passed both ERC and DRC with 0 violations; **Observed** runs completed full pipeline execution and 3D inspection with documented findings.

| Level | Example | Status | Layers | Nets | Run Time (`Sch + PCB`) | Focus & Demonstrated Capabilities |
| :---: | :--- | :---: | :---: | :---: | :---: | :--- |
| 1 | [LedBreakout](#level-1--ledbreakout-minimal-led-breakout-verified) | **Verified** | 2 | 3 | `16.9 s + 90.9 s` (`0.3 s` route) | End-to-end pipeline, trivial placement, fast turnaround |
| 2 | [ClimaStick](#level-2--climastick-2-layer-i2c-sensor-breakout-verified) | **Verified** | 2 | 8 | `18.0 s + 25.1 s` (`1.0 s` route) | Component selection, edge connector, fabricator profile |
| 3 | [MotorDriver](#level-3--motordriver-2-layer-dc-motor-driver-verified) | **Verified** | 2 | 9 | `25.5 s + 32.7 s` (`2.5 s` route) | High-current `1.5 mm` traces, thermal vias, logic/power separation |
| 4 | [RP2040Board](#level-4--rp2040board-4-layer-rp2040-usb-microcontroller-observed) | Observed | 4 | 24 | `19.3 s + 65.8 s` (`23.4 s` route) | QFN-56 fanout, USB 1.1 diff pair, crystal, 3.3V regulation |
| 5 | [OpenHVAC](#level-5--openhvac-variant-of-an-existing-open-hardware-pcb-observed) | Observed | 4 | 30 | `26.4 s + 328.6 s` (`109.4 s` route) | Open-hardware mechanical reuse (`outline_polygon_mm`, anchors) |
| 6 | [LoRaNode](#level-6--loranode-battery-powered-lora-sensor-node-observed) | Observed | 4 | 25 | `20.3 s + 145.1 s` (`27.7 s` route) | RF antenna keep-out, dual power rails, current-sense jumper |
| 7 | [UsbAudio](#level-7--usbaudio-mixed-signal-usb-audio-interface-verified) | **Verified** | 4 | 58 | `20.1 s + 936.5 s` (`374.0 s` route) | Mixed-signal A/D separation, I2S routing, clock isolation |
| 8 | [Retro6502-HDMI](#level-8--retro6502-hdmi-8-bit-6502--ecp5-computer-observed) | Observed | 4 | 134 | `18.5 s + 1354.3 s` (`831.9 s` route) | Multi-IC parallel buses, HDMI TMDS, RP2040 bridge |
| 9 | [IndustrialEth](#level-9--industrialeth-4-layer-industrial-ethernet-observed) | Observed | 4 | 53 | `17.9 s + 1225.1 s` (`312.9 s` best route) | Critical 50 MHz RMII clock, RJ45 magnetics, dual-buck 24V input |
| 10 | [BgaRfBenchmark](#level-10--bgarfbenchmark-beyond-current-limits-bga--rf-6-layers-benchmark) | Benchmark (Observed) | 6 | 61 | `15.9 s + 1751.4 s` (`604.0 s` timeout) | Boundary test: BGA (`csfBGA285`), `jlcpcb-hdi`, controlled impedance |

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
- **Routing & EMC:** `100% routed` (`2` passes, `0.33 s` FastRoute, `90.9 s` PCB + `16.9 s` sch/ERC), `HPWL=16.42 mm`, `3` GND stitching vias, `max_decoupling=2.46 nH / 2.08 mm` (`C1->D1`), `8` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `J1` header inside `Edge.Cuts`, all 5 parts on `F.Cu`, no 3D collisions; minor silkscreen clipping/overlap (`J1`/`D1` at board edges, `C1`/`TP_GND`)
- **Observed Bugs / Feedback:** `anchors.J1.side: "F.Cu"` initially failed schema validation (subsequently aliased to `"top"`/`"bottom"` in `constraints.py`); silkscreen auto-placement still clips near board edges; `out_of_bounds=1` metric mismatches `DRC=0`.

| Top View | Bottom View |
| :---: | :---: |
| ![LedBreakout 3D Top](assets/ledbreakout-3d.png) | ![LedBreakout 3D Bottom](assets/ledbreakout-3d-bottom.png) |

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

- **Board:** `40.0 × 25.0 mm`, 2 layers (`F.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M2.5 corner mounting holes
- **BOM / Netlist:** `20` components (`SHT40-AD1B-R2`, `AP2112K-3.3`, USB-C, JST-SH, LED, passives, test points, M2.5 holes), `8` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`2` warnings) · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`2` passes, `1.0 s` FastRoute, `25.1 s` PCB + `18.0 s` sch/ERC), `HPWL=85.83 mm`, `7` GND stitching vias, `max_decoupling=12.24 nH / 14.30 mm` (`C1->U1`), `8` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `J1`/`J2` edge connectors face outward with pads inside, M2.5 holes clear, no 3D collisions; minor silkscreen overlap (`TP_VBUS`/`TP_GND`, `R5` clipped)
- **Observed Bugs / Feedback:** Triggered the empty-courtyard `MH1..MH4` bug (subsequently fixed in `pcb_adapter.py`); stock KiCad 10 `SHT4x_NoCentralPad` `F.Cu` keepout blocked pad escape until overridden locally; decoupling caps `C1..C3` placed 6.9–14.3 mm away (`decoupling_over_limit`).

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

- **Board:** `45.0 × 30.0 mm`, 2 layers (`F.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M3 corner mounting holes
- **BOM / Netlist:** `19` components (`DRV8871DDA`, `AMS1117-5.0`, 2× `PT-1,5-2-3.5` screw terminals, `JST-PH`, passives, test points, M3 holes), `9` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`2` passes, `2.5 s` FastRoute, `32.7 s` PCB + `25.5 s` sch/ERC), `HPWL=157.51 mm`, `9` GND stitching vias, `max_decoupling=16.62 nH / 19.78 mm` (`C3->U2`), `8` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `J1`/`J2` (bottom) and `J3` (top) face outward, M3 holes clear, no 3D height collisions; `D1` silkscreen close to `TP_5V`/`U2`
- **Observed Bugs / Feedback:** `drv8871dda.json` referenced `_ThermalVias` (`0.20 mm` drills failing JLCPCB `0.30 mm` min drill — subsequently fixed in `data/components/drv8871dda.json`); grey `.wrl` 3D proxies overlapped official KiCad models due to `_3DMODELS_DIR` resolving to `data/` (subsequently fixed in `pcb_adapter.py`).

| Top View | Bottom View |
| :---: | :---: |
| ![MotorDriver 3D Top](assets/motordriver-3d.png) | ![MotorDriver 3D Bottom](assets/motordriver-3d-bottom.png) |

---

## Level 4 — RP2040Board: 4-Layer RP2040 USB Microcontroller (Observed)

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

- **Board:** `55.0 × 35.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M2.5 corner mounting holes
- **BOM / Netlist:** `39` components (`RP2040` QFN-56, `W25Q32JVSS`, `AP2112K-3.3`, 12 MHz crystal, USB-C `USB4105`, SWD header, `BOOTSEL`, passives, M2.5 holes), `24` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`1` warning) · KiCad DRC `4` violations (`hole_clearance` inside stock `USB4105` footprint), `0` unconnected
- **Routing & EMC:** `100% routed` (`18` passes, `23.4 s` FastRoute, `65.8 s` PCB + `19.3 s` sch/ERC), `HPWL=356.66 mm`, `17` GND stitching vias, `max_decoupling=28.61 nH / 34.76 mm` (`C10->U1`)
- **3D Visual Review (`pcb-3d-review`):** `J1` USB-C flush on bottom edge facing outward, M2.5 holes clear, no 3D collisions; minor silkscreen overlaps (`TP_VBUS`/`C1`, `TP_GND`/`R7`, `SW1`/`C12`)
- **Observed Bugs / Feedback:** Remaining 4 DRC errors are `hole_clearance` (`0.1944 mm` < `0.25 mm`) inside KiCad's stock `USB4105` footprint; exposed `Default` netclass case-sensitivity (`54` clearance errors, fixed), `QSPI_SCLK` `i2c_pullup` false-positive (fixed in `group_rules.py`), and `C10`/`C11` decoupling placed 27–35 mm from `U1`.

| Top View | Bottom View |
| :---: | :---: |
| ![RP2040Board 3D Top](assets/rp2040board-3d.png) | ![RP2040Board 3D Bottom](assets/rp2040board-3d-bottom.png) |

---

## Level 5 — OpenHVAC: Variant of an Existing Open-Hardware PCB (Observed)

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

- **Board:** `54.102 × 42.291 mm` (14-vertex Forhorse v2 `outline_polygon_mm`), 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` profile, 2× M3 mounting holes
- **BOM / Netlist:** `62` components (`ESP32-C6-MINI-1`, `TPS54302`, `AP2112K-3.3`, `USBLC6-2SC6`, dual `SN74LVC1T45DBV`, `JST XH`, `USB-C`, `BOOT`/`RST`), `30` nets
- **Verification:** KiCad ERC `0` errors (`4` warnings) · KiCad DRC `29` violations (`25` `USB_DIFF` clearance vs `0.20 mm`, `4` `hole_clearance`), `1` unconnected (`ESP_USB_DM`)
- **Routing & EMC:** `1 unrouted` (`109.4 s` FastRoute, `328.6 s` PCB + `26.4 s` sch/ERC), `HPWL=905.31 mm`, `7` GND stitching vias, `max_smps_loop=6.30 nH`, `max_decoupling=37.99 nH / 46.49 mm` (`C4->U2`)
- **3D Visual Review (`pcb-3d-review`):** `USB1` (left), `J1` (right), and `U4` antenna (downward) oriented outward; M3 holes clear; caught oversized `.wrl` 3D proxy box on `U4` (subsequently fixed in `pcb_adapter.py`)
- **Observed Bugs / Feedback:** Exposed `MH1`/`MH2` self-overlap in `annealer.py` (fixed) and oversized `.wrl` 3D proxy on `U4` (fixed in `pcb_adapter.py`); KiCad's `ESP32-C6-MINI-1` `F.CrtYd` includes a `43.2×31.9 mm` T-wing keepout; `USB_DIFF` (`0.15 mm` gap) hit `0.20 mm` DRC clearance; `tps54331dr.json` symbol `TPS54331D` is absent in KiCad 10.

| Top View | Bottom View |
| :---: | :---: |
| ![OpenHVAC 3D Top](assets/openhvac-3d.png) | ![OpenHVAC 3D Bottom](assets/openhvac-3d-bottom.png) |

---

## Level 6 — LoRaNode: Battery-Powered LoRa Sensor Node (Observed)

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
- **BOM / Netlist:** `28` components (`STM32L071KBT6` LQFP-32, `RFM95W-868S2`, `MCP1700T-3302E/TT`, `CR123A` SMD holder on `B.Cu`, edge SMA `J_ANT`, `I_MEAS` jumper + `0R` shunt, `J_PROTO` 2×4, SWD header), `25` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`2` warnings) · KiCad DRC `43` clearance violations (`0.168–0.184 mm` vs `0.200 mm`), `0` unconnected
- **Routing & EMC:** `100% routed` (`5` passes, `27.7 s` FastRoute, `145.1 s` PCB + `20.3 s` sch/ERC), `HPWL=586.39 mm`, `10` GND stitching vias, `max_decoupling=25.75 nH / 31.19 mm` (`C_NRST->U_MCU`)
- **3D Visual Review (`pcb-3d-review`):** `J_ANT` SMA points outward on right edge, `BT1` clean on `B.Cu`, M2.5 holes clear; caught `J_PROTO` placed on `F.Cu` instead of `B.Cu` (unanchored `side` constraint gap) and `F.SilkS` edge/pad overlaps
- **Observed Bugs / Feedback:** `43` DRC clearance violations (`0.168–0.184 mm` vs `0.200 mm`) caused by uninitialized `Default` netclass in `.kicad_pro` (subsequently fixed in `pcb_adapter.py`); no `side: "bottom"` constraint exists for unanchored components (`J_PROTO`); asymmetric `SMA_Amphenol_132289_EdgeMount` courtyard pushed `U_RF` inward.

| Top View | Bottom View |
| :---: | :---: |
| ![LoRaNode 3D Top](assets/loranode-3d.png) | ![LoRaNode 3D Bottom](assets/loranode-3d-bottom.png) |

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
- **BOM / Netlist:** `86` components (`XU208-256-TQ64`, `PCM5102A` DAC, `TPA6132A2RTE` headphone amp, 24.000 MHz + 24.576 MHz oscillators, `W25Q32JVSS`, USB-C + `USBLC6-2SC6`, 3.5 mm jack, dual `AP2112K-3.3` + `TLV62569DBVR`), `58` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`3` warnings) · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`20` passes, `374.0 s` final FastRoute, `936.5 s` PCB + `20.1 s` sch/ERC), `HPWL=1483.30 mm`, `27` GND stitching vias, `max_smps_loop=12.75 nH`, `max_decoupling=37.49 nH / 45.86 mm` (`C_1V0_OUT->U_XMOS`)
- **3D Visual Review (`pcb-3d-review`):** `J_USB` (left) faces outward, M3 holes clear, no 3D height collisions; **caught `J_HP` 3.5 mm jack oriented inward** at `270°` (should be `90°`) and dense central silkscreen overlaps
- **Observed Bugs / Feedback:** `xu208-256-tq64.json` and `tpa6132a2rte.json` referenced `_ThermalVias` (`0.20 mm` drills, subsequently fixed in `data/components/`); `XMOS:XU208-256-TQ64` lacks a stock KiCad 10 symbol; negative charge-pump rail `-3.3 V` (`AMP_HPVSS`) is rejected by `power_rails`; `3D` check proved essential to catch `J_HP` inward rotation.

| Top View | Bottom View |
| :---: | :---: |
| ![UsbAudio 3D Top](assets/usbaudio-3d.png) | ![UsbAudio 3D Bottom](assets/usbaudio-3d-bottom.png) |

---

## Level 8 — Retro6502-HDMI: 8-Bit 6502 + ECP5 Computer (Observed)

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

- **Board:** `100.0 × 75.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M3 corner mounting holes
- **BOM / Netlist:** `98` components (`W65C02S6TQG-14`, `LFE5U-25F-6TN144C`, `RP2040`, `AS6C4008-55TIN` SRAM, `W25Q128JVS` + `W25Q32JVSS`, HDMI, microSD, 2× USB-C), `134` nets
- **Verification:** KiCad ERC `0` errors (`3` warnings) · KiCad DRC `239` violations (`168` clearance around `0.4 mm` QFN-56 `RP2040`, `50` `copper_edge_clearance`), `148` unconnected
- **Routing & EMC:** `7 unrouted` (`831.9 s` best FastRoute, `1354.3 s` PCB + `18.5 s` sch/ERC), `HPWL=5754.77 mm`, `57` GND stitching vias, `max_smps_loop=6.91 nH`, `max_decoupling=35.59 nH / 43.49 mm`
- **3D Visual Review (`pcb-3d-review`):** All 4 edge connectors (`J_USB_DBG`, `J_USB_HOST`, `J_HDMI`, `J_SD`) face outward, M3 holes clear; `J_JTAG` header sits tight behind `J_HDMI` and dense IC silkscreen overlaps
- **Observed Bugs / Feedback:** `lfe5u-25f-6tn144c.json` only defines 98/144 pins (missing dedicated power/GND/JTAG pins) and lacks a stock `.kicad_sym`; `0.4 mm` QFN-56 `RP2040` hit `0.20 mm` `Default` netclass DRC clearance (`168` violations, `Default` sync subsequently fixed in `pcb_adapter.py`); `7` perimeter pads on `J_USB_*` remained unrouted.

| Top View | Bottom View |
| :---: | :---: |
| ![Retro6502-HDMI 3D Top](assets/retro6502-hdmi-3d.png) | ![Retro6502-HDMI 3D Bottom](assets/retro6502-hdmi-3d-bottom.png) |

---

## Level 9 — IndustrialEth: 4-Layer Industrial Ethernet (Observed)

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

- **Board:** `90.0 × 60.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M3 corner mounting holes
- **BOM / Netlist:** `87` components (`STM32F407VETx` LQFP-100, `LAN8720A` QFN-24, `HR911105A` RJ45 MagJack, 50 MHz osc, `TPS5430DDA` + `TLV62569DBVR` bucks, `TJA1051T-3` CAN, `SP3485EN` RS485, TVS/ESD), `53` nets
- **Verification:** KiCad ERC `0` errors (`1` warning) · KiCad DRC `170` violations (`168` clearance), `1` unconnected (`U_PHY` pad 25 `GND` thermal pad)
- **Routing & EMC:** `1 unrouted` (`312.9 s` best FastRoute, `1225.1 s` PCB total across 3 attempts), `HPWL=1770.10 mm`, `36` GND stitching vias, `1291` track segments (`2887.79 mm`)
- **3D Visual Review (`pcb-3d-review`):** M3 holes clear, no tall collisions; caught offset `.wrl` 3D proxy boxes on asymmetric-origin footprints (`J_CAN_PWR`, `J_RS485`, `J_ETH`, subsequently fixed in `pcb_adapter.py`) and crowded silkscreen
- **Observed Bugs / Feedback:** `sch_compiler.py` routed a vertical `VCC_3V3` wire across `LAN8720A` pin 6 (`PHY_VDDCR`), causing 1 ERC warning; post-DRC reroute + mixed `0.20 mm` class clearances left `168` DRC clearance violations and `1` unrouted `GND` thermal pad on `U_PHY`; `build_report.json`/`md` are skipped on `pcb build` `drc_fail`.

| Top View | Bottom View |
| :---: | :---: |
| ![IndustrialEth 3D Top](assets/industrialeth-3d.png) | ![IndustrialEth 3D Bottom](assets/industrialeth-3d-bottom.png) |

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

### Observed Benchmark Run (`sandbox-agent/BgaRfBenchmark`)

- **Board:** `80.0 × 60.0 mm`, 6 layers (`JLC06161H-3313`), `jlcpcb-hdi` profile, `79` components (`LFE5U-12F-6MG285C` `csfBGA285`, `ESP32-S3-WROOM-1-N8R8`, `AD9226ARSZ`, `USB-C`, `W25Q128JVS`), `61` nets
- **Placement:** `HPWL=2030.78 mm`, `overlaps=0` (`25.28 s`)
- **Routing & EMC (boundary hit):** `23 unrouted` (`604.0 s` FastRoute timeout on final attempt, `1610.1 s` FastRoute total, `1751.4 s` PCB + `15.9 s` sch/ERC), `29` GND stitching vias, `ESD in-line=PASS`, `max_smps_loop=12.19 nH`, `max_decoupling=40.76 nH / 50.28 mm` (`C_1V1_OUT->U_FPGA`), KiCad DRC `227` violations / `46` unconnected (exposed `Default` netclass `0.20 mm` sync bug, subsequently fixed in `pcb_adapter.py`)
- **3D Visual Review (`pcb-3d-review`):** `J_USB` (bottom) and `U_ESP` antenna (top) point outward, M3 holes clear; caught oversized `U_ESP` 3D proxy slab (subsequently fixed in `pcb_adapter.py`), `J_ADC_IN` far from `U_ADC`, and dense passive silkscreen overlaps
- **Observed Bugs / Feedback:** `.kicad_pro` lacked `net_settings.classes[0]` (`Default`), so KiCad DRC enforced `0.20 mm` instead of `jlcpcb-hdi`'s `0.09 mm` (subsequently fixed in `pcb_adapter.py`); `Custom_MixedSignal.kicad_sym` was missing alongside `data/footprints/`; `285`-ball BGA with `123` `GND` pads timed out at `604 s`/attempt leaving `23` unrouted items.

| Top View | Bottom View |
| :---: | :---: |
| ![BgaRfBenchmark 3D Top](assets/bgarfbenchmark-3d.png) | ![BgaRfBenchmark 3D Bottom](assets/bgarfbenchmark-3d-bottom.png) |
