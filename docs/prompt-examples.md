# Effective Prompt Examples

When working with `prompt2gerber` (either via an IDE agent after `prompt2gerber --init` or via `prompt2gerber generate`), the best prompts focus on **functional intent, reliability goals, target PCB fabricator (`jlcpcb`, `pcbway`, or `oshpark`), and mechanical constraints** — leaving low-level electrical details (CC resistors, level shifting, decoupling, compensation values, ESD/TVS selection) for the LLM to derive from the reference design and component datasheets.

> **Tip:** You do **not** need to repeat the build workflow (`datasheet-extract`, `prompt2gerber pins`, `sch build`, `pcb build`) in your prompt; the generated workspace agent instructions (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursor/rules/`) already enforce it. Replace `--agent antigravity` below with your preferred agent (`antigravity`, `claude`, `codex`, `copilot`, or `cursor`).

## Benchmark Environment

All observed metrics, timings, and 3D renders below were recorded on:

- **CPU:** Intel Core i7-6700HQ (4 cores / 8 threads @ 2.60 GHz)
- **RAM:** 32 GB (31.9 GB usable)
- **OS:** Microsoft Windows 10 Pro (`10.0.19045`)
- **Toolchain:** `prompt2gerber 0.1.15`, `KiCad 10.0.8`, `FastRoute v0.2.0`

## Difficulty Progression (Unified List, Levels 1–19)

All **19** examples (both already-run benchmarks and **Proposed** domain benchmarks) are unified below in ascending order of PCB engineering difficulty — from a 3-component 2-layer breakout to 6-layer USB 3.0 / BGA + RF stress tests, plus targeted **Proposed** regression specs. Examples marked **Verified** passed both ERC and DRC with 0 violations; **Observed** runs completed full pipeline execution and 3D inspection with documented findings; **Proposed** examples are ready-to-run specs not yet executed.

| Rank | Example | Status | Layers | Nets / Board | Run Time (`Sch + PCB`) | Focus & Demonstrated Capabilities |
| :---: | :--- | :---: | :---: | :---: | :---: | :--- |
| 1 | [LedBreakout](#level-1--ledbreakout-minimal-led-breakout-verified) | **Verified** | 2 | 3 nets | `20.9 s + 28.1 s` (`0.1 s` route) | End-to-end pipeline, `STEP` OK, `0` ERC/DRC |
| 2 | [ClimaStick](#level-2--climastick-2-layer-i2c-sensor-breakout-verified) | **Verified** | 2 | 8 nets | `23.9 s + 35.2 s` (`0.5 s` route) | `STEP` OK, `max_decoupling=2.18 mm`, `0` DRC |
| 3 | [MotorDriver](#level-3--motordriver-2-layer-dc-motor-driver-observed) | Observed | 2 | 9 nets | `24.8 s + 35.2 s` (`1.4 s` route) | High-current `1.5 mm`, `STEP` OK (`0` viol / `1` unrouted) |
| 4 | [RP2040Board](#level-4--rp2040board-4-layer-rp2040-usb-microcontroller-verified) | Observed | 4 | 24 nets | `17.8 s + 123.1 s` (`84.5 s` route) | QFN-56 fanout, USB 1.1 diff, `STEP` OK (`1` edge-via DRC) |
| 5 | [OpenHVAC](#level-5--openhvac-variant-of-an-existing-open-hardware-pcb-verified) | **Verified** | 4 | 34 nets | `25.7 s + 215.8 s` (`156.6 s` route) | Mechanical reuse, `STEP` OK, `max_smps_loop=4.04 nH` (`0` DRC) |
| 6 | [LoRaNode](#level-6--loranode-battery-powered-lora-sensor-node-verified) | Observed | 4 | 25 nets | `22.8 s + 88.3 s` (`14.0 s` route) | RFM95W keepout, `STEP` OK (`J_PROTO`/`MH1` DRC) |
| 7 | [UsbPdSupply](#d1--usbpdsupply-4-layer-usb-c-pd-12v--3a-buck-boost-observed) | **Verified** | 4 | 43 nets | `23.9 s + 536.9 s` (`465.8 s` route) | `CH224K` PD + `LM5176` buck-boost `12 V / 3 A`, `STEP` OK (`0` DRC) |
| 8 | [Bms3S](#d2--bms3s-4-layer-3s-li-ion-battery-management-system-observed) | **Verified** | 4 | 33 nets | `22.6 s + 152.1 s` (`97.7 s` route) | `BQ7692003PW` + `INA219`, 2× NTC, `STEP` OK (`0` DRC) |
| 9 | [LoRaRfDiscrete](#d4--lorarfdiscrete-4-layer-discrete-868-mhz-sx1262-rf-observed) | Observed | 4 | 39 nets | `28.3 s + 1129.9 s` (`972.9 s` route) | Bare `SX1262`, TCXO, pi-network, `50 Ω`, SMA, `STEP` OK (`1` DRC / `2` unrouted) |
| 10 | [UsbAudio](#level-7-1--usbaudio-mixed-signal-usb-audio-interface-observed) | **Verified** | 4 | 46 nets | `30.8 s + 273.5 s` (`214.0 s` route) | Mixed-signal A/D, `-3.3 V`, `esd_offline=0`, `STEP` OK (`0` DRC) |
| 11 | [OBD2Scanner](#level-7-2--obd2scanner-4-layer-automotive-esp32-s3-obd-ii-scanner-observed) | **Verified** | 4 | 40 nets | `28.3 s + 182.8 s` (`94.6 s` route) | Custom J1962M, CAN + K-Line, ESP32-S3, `STEP` OK (`0` DRC) |
| 12 | [IndustrialEth](#level-9--industrialeth-4-layer-industrial-ethernet-observed) | Observed | 4 | 54 nets | `73.7 s + 836.4 s` (`737.2 s` route) | 50 MHz RMII, RJ45, `0` ERC, `0` DRC viol, `STEP` OK (`4` unrouted) |
| 13 | [IndustrialCtrl](#d3--industrialctrl-4-layer-stm32g474-isolated-industrial-controller-observed) | Observed | 4 | 73 nets | `37.8 s + 288.2 s` (`170.0 s` route) | `STM32G474`, iso RS485, CAN FD, opto 24 V, `0–10 V`/`4–20 mA`, **`DRC 0/0`** (`1` ERC `GND_ISO`) |
| 14 | [Retro6502-HDMI](#level-8--retro6502-hdmi-8-bit-6502--ecp5-computer-observed) | Observed | 4 | 134 nets | `28.0 s + 1131.8 s` (`1014.6 s` route) | `100% routed`, `HPWL=3556 mm`, `esd_offline=0`, `STEP` OK (`2` `J_SD` DRC) |
| 15 | [LogicAnalyzer16](#d5--logicanalyzer16-6-layer-fpga--usb-30--esp32-s3--oled-observed) | Observed | 6 | 143 nets | `64.3 s + 2452.2 s` (`2221.7 s` route) | `LFE5U-25F`, `FT601Q` USB 3.0, `ESP32-S3`, 16 inputs, OLED + `top_cutouts`, `STEP` (`9` DRC, `11` unrouted) |
| 16 | [BgaRfBenchmark](#level-10--bgarfbenchmark-beyond-current-limits-bga--rf-6-layers-benchmark) | Benchmark (Observed) | 6 | 57 nets | `21.5 s + 1575.1 s` (`1495.5 s` route) | BGA `csfBGA285`, `jlcpcb-hdi`, `STEP` OK (`1` DRC short / `0` unrouted) |
| 17 | [BleChipAnt](#d6--blechipant-4-layer-compact-24-ghz-chip-antenna-proposed) | Proposed | 4 | ~15 nets | *TBD (< 3 min target)* | Fast `if-006` keepout + `if-007` ordered RF chain (`IC → pi-network → chip ant`) |
| 18 | [DoubleSidedNode](#d7--doublesidednode-4-layer-ultra-compact-double-sided-node-proposed) | Proposed | 4 | ~18 nets | *TBD (< 3 min target)* | `--double-sided` `B.Cu` passives, two-sided `polish_board_dfm()`, bottom 3D |
| 19 | [MultiGroundIso](#d8--multigroundiso-4-layer-multi-domain-isolated-grounds-proposed) | Proposed | 4 | ~28 nets | *TBD* | `GND` / `GND_ISO` / `AGND` / `PE`, multi-`PWR_FLAG` `global_label`, split zones |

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
- **Routing & EMC:** `100% routed` (`2` passes, `0.41 s` FastRoute, `92.4 s` PCB + `18.4 s` sch/ERC), `HPWL=18.28 mm`, `3` GND stitching vias, `max_decoupling=6.26 nH / 6.83 mm` (`C1->D1`), `8` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `J1` header inside `Edge.Cuts`, all 5 parts on `F.Cu`, no 3D collisions; `TP_GND` silkscreen clipped at right edge and `TP_5V` label overlaps a via
- **Observed Bugs / Feedback:** `C1->D1` placed at `6.83 mm` (`decoupling_over_limit`); `TP_GND` silkscreen clipped at right edge (`out_of_bounds=1`); `drc_sec=69.8 s` dominates runtime on trivial 2-layer boards.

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

- **Board:** `40.0 × 25.0 mm`, 2 layers (`F.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M2.5 corner mounting holes (via `board.mounting_holes`)
- **BOM / Netlist:** `16` BOM components (`SHT40-AD1B-R2`, `AP2112K-3.3`, USB-C, JST-SH, LED, passives, test points) + `4` NPTH `MH1..MH4` (`20` PCB footprints), `8` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`1` warning) · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`2` passes, `1.3 s` FastRoute, `70.1 s` total: `26.3 s` sch/ERC + `43.8 s` PCB), `HPWL=104.32 mm`, `10` GND stitching vias, `max_decoupling=4.45 nH / 4.56 mm` (`C3->U1`), `8` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `J1`/`J2` edge connectors face outward with pads inside, M2.5 holes clear, no 3D collisions, `D1` silkscreen close to pads without overlapping copper
- **Observed Bugs / Feedback:** Both `board.mounting_holes` NPTH drills and `data/footprints/` `SHT4x_NoCentralPad` worked out of the box; `C2`/`C3` swapped relative to `near` hints on shared `VCC_3V3` rail (tracked in `TODO.md`).

| Top View | Bottom View |
| :---: | :---: |
| ![ClimaStick 3D Top](assets/climastick-3d.png) | ![ClimaStick 3D Bottom](assets/climastick-3d-bottom.png) |

---

## Level 3 — MotorDriver: 2-Layer DC Motor Driver (Observed)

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

- **Board:** `45.0 × 30.0 mm`, 2 layers (`F.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M3 corner mounting holes (via `board.mounting_holes`)
- **BOM / Netlist:** `15` BOM components (`DRV8871DDA`, `AMS1117-5.0`, 2× `MKDS-1,5-2-5.08`, `JST-PH`, passives, test points) + `4` NPTH `MH1..MH4`, `9` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`1` warning) · KiCad DRC `1` clearance violation (`0.15 mm` vs `0.20 mm` between `GND` via and `U2.2`), `0` unconnected
- **Routing & EMC:** `100% routed` (`5` passes, `0.5 s` FastRoute, `60.0 s` total: `15.3 s` sch/ERC + `44.7 s` PCB), `HPWL=213.82 mm`, `7` GND stitching vias + `9` PowerPAD thermal vias, `max_decoupling=16.6 nH / 19.75 mm` (`C4->U2`), `8` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `J1`/`J2` (bottom) face outward cleanly, M3 holes clear, no 3D collisions; `J3` (top) recessed ~3.5 mm inward from top edge, and `TP_5V` silkscreen overlaps `C1`
- **Observed Bugs / Feedback:** `drv8871dda.json` without `_ThermalVias` passed cleanly; `1` `GND` via-to-`U2.2` clearance DRC (`stitcher.py` TODO) and symmetric half-extents doubling pin-1-origin `MKDS` courtyards (`annealer.py` TODO).

| Top View | Bottom View |
| :---: | :---: |
| ![MotorDriver 3D Top](assets/motordriver-3d.png) | ![MotorDriver 3D Bottom](assets/motordriver-3d-bottom.png) |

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

- **Board:** `55.0 × 35.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M2.5 corner mounting holes (via `board.mounting_holes`)
- **BOM / Netlist:** `36` BOM components (`RP2040` QFN-56, `W25Q32JVSS`, `AP2112K-3.3`, 12 MHz crystal, USB-C `USB4105`, SWD header, `BOOTSEL`, passives, test points) + `4` NPTH `MH1..MH4`, `24` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`1` warning) · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`18` passes, `71.5 s` FastRoute, `156.7 s` total: `30.5 s` sch/ERC + `126.2 s` PCB), `HPWL=354.25 mm`, `16` GND stitching vias, `max_decoupling=13.55 nH / 16.27 mm` (`C_X1->U_MCU`), `10` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `J_USB` (`USB4105`) flush on bottom edge facing outward with `R_DM`/`R_DP` right behind, M2.5 holes clear, no 3D collisions; `C_LDO_OUT` silkscreen clipped at right edge and `C_X1`/`C_DVDD*` labels crowded
- **Observed Bugs / Feedback:** Both `Default` netclass sync and `data/footprints/` `USB4105` override passed cleanly with `0` DRC violations; silkscreen clipping/crowding on dense clusters remains minor.

| Top View | Bottom View |
| :---: | :---: |
| ![RP2040Board 3D Top](assets/rp2040board-3d.png) | ![RP2040Board 3D Bottom](assets/rp2040board-3d-bottom.png) |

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

- **Board:** `54.102 × 42.291 mm` (14-vertex Forhorse v2 `outline_polygon_mm`), 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` profile, 2× M3 mounting holes
- **BOM / Netlist:** `64` components (`ESP32-C6-MINI-1`, `TPS54233DR`, `AP2112K-3.3`, `USBLC6-2SC6`, dual `SN74LVC1T45DBV`, `JST XH`, `USB-C`, `BOOT`/`RST`, 7 `B.Cu` test points via `side_overrides`), `34` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`1–2` warnings) · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`20` passes, `54.6 s` FastRoute, `130.2 s` total: `25.2 s` sch/ERC + `105.0 s` PCB), `HPWL=897.72 mm`, `10` GND stitching vias, `max_smps_loop=5.59 nH`, `max_decoupling=43.20 nH / 53.67 mm` (`C1->U2`), `10` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `USB1` (left), `J1` (right), and `U4` antenna (downward over `ESP32_C6_RF_ANTENNA` keepout) oriented outward; M3 holes clear; all 7 `TestPoint`s on `B.Cu`; clean `.wrl` 3D proxy sizing; `RST` and 2 `B.Cu` test point labels clipped at edge
- **Observed Bugs / Feedback:** Passed `ERC=0` + `DRC=0` cleanly; KiCad's stock `ESP32-C6-MINI-1` `F.CrtYd` includes a `43.2×31.85 mm` T-wing keepout requiring a tight body-courtyard local footprint on compact boards; `C1->U2` placed at `53.67 mm`.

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
- **BOM / Netlist:** `30` components (`STM32L071KBT6` LQFP-32, `RFM95W-868S2`, `MCP1700T-3302E/TT`, `CR123A` SMD holder on `B.Cu`, edge antenna `AE1`, `JP1` + `0R` shunt, `J_PROTO` 2×4 on `B.Cu` via `side_overrides`, SWD header, 5 test points), `25` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`3` warnings) · KiCad DRC `0` violations, `0` unconnected
- **Routing & EMC:** `100% routed` (`4` passes, `5.9 s` FastRoute, `60.5 s` total: `18.2 s` sch/ERC + `42.3 s` PCB), `HPWL=498.22 mm`, `15` GND stitching vias, `max_decoupling=22.46 nH / 27.07 mm` (`C7->U2`), `10` Gerber files + `1` drill file
- **3D Visual Review (`pcb-3d-review`):** `AE1` extends cleanly past right edge, `BT1` and `J_PROTO` clean on `B.Cu` without collision, M2.5 holes clear; `TP_VBAT`/`TP_VBAT_RAW` silkscreen labels slightly overlap `JP1`/`C1`
- **Observed Bugs / Feedback:** Passed `ERC=0` + `DRC=0` cleanly (`side_overrides` placed `J_PROTO` and `BT1` on `B.Cu` without locking XY); KiCad's stock `Bulgin_BX0123_1xCR123` and `NiceRF_SW868-TH13` have pin-1 origins doubled by symmetric half-extents (`annealer.py` TODO).

| Top View | Bottom View |
| :---: | :---: |
| ![LoRaNode 3D Top](assets/loranode-3d.png) | ![LoRaNode 3D Bottom](assets/loranode-3d-bottom.png) |

---

## Level 7-1 — UsbAudio: Mixed-Signal USB Audio Interface (Observed)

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
- **BOM / Netlist:** `68` components (`XU208-256-TQ64`, `PCM5102A` DAC, `TPA6132A2RTE` headphone amp, 24.000 MHz + 24.576 MHz oscillators, `W25Q32JVSS`, USB-C + `USBLC6-2SC6`, 3.5 mm jack, `AP2112K-3.3` + `TLV62569DBVR`, `-3.3V` rail, 8 test points), `46` nets
- **Verification:** KiCad ERC `0` errors (`2` warnings) · KiCad DRC `0` clearance violations, `11` unconnected (`ANALOG_AUDIO` locked to `["In2.Cu"]` without `"F.Cu"`)
- **Routing & EMC:** `677` tracks, `120` vias (`24` GND stitching vias), `69.1 s` FastRoute (`183.2 s` total: `18.6 s` sch/ERC + `164.6 s` PCB), `HPWL=1054.74 mm`, `max_smps_loop=9.70 nH`, `max_decoupling=36.30 nH / 44.37 mm` (`C_XMOS_CORE3->U_XMOS`)
- **3D Visual Review (`pcb-3d-review`):** `J_USB` (left) faces outward, M3 holes clear, no 3D height collisions; `J_HP` `.wrl` proxy renders as a rectangular block rather than showing the horizontal barrel; dense silkscreen overlaps around `U_XMOS`/`U_LDO_3V3`
- **Observed Bugs / Feedback:** `XMOS:XU208-256-TQ64` `.kicad_sym` fallback and negative `-3.3 V` `power_rails` both worked cleanly; locking `ANALOG_AUDIO` to `["In2.Cu"]` only prevented SMD pad fanout (`TODO.md`).

| Top View | Bottom View |
| :---: | :---: |
| ![UsbAudio 3D Top](assets/usbaudio-3d.png) | ![UsbAudio 3D Bottom](assets/usbaudio-3d-bottom.png) |

---

## Level 7-2 — OBD2Scanner: 4-Layer Automotive ESP32-S3 OBD-II Scanner (Observed)

Demonstrates an automotive 12V mixed-protocol board with a custom right-angle 16-pin SAE J1962M edge connector, load-dump/reverse-polarity protection, switching + LDO dual-stage power, differential CAN + 12V K-Line transceivers, testbench jumpers/headers, and 2.4 GHz RF keepout.

**Initialize workspace:**
```bash
prompt2gerber --init OBD2Scanner --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer ESP32-S3 automotive OBD-II diagnostic scanner and ECU-testbench PCB
(12V passenger vehicles only, JLCPCB JLC04161H-3313 stackup: F.Cu / In1.Cu solid GND / In2.Cu power+signals / B.Cu,
90.0 x 45.0 mm with four corner M3 mounting holes) prioritizing clean signal integrity and automotive EMC
(continuous In1.Cu ground reference under CAN/USB/RF, tight high-di/dt buck switching loops, inline ESD placement,
and clean return paths).

Use a right-angle 90-degree PCB-edge SAE J1962M 16-pin male OBD-II connector
(J1, edge_flush on one short edge, custom footprint in libs/footprints/ with 2x8 4.0 mm pitch THT pins + mounting pegs):
- Pin 4 (Chassis GND) & Pin 5 (Signal GND) -> GND
- Pin 6 -> CANH, Pin 14 -> CANL
- Pin 7 -> K_LINE, Pin 16 -> +12V_BATT

Include the full feature set, headers, jumpers, and principal components:
- 12V automotive front-end: 1.1 A / 33 V PPTC fuse (F1, 1812L110/33MR), 16 V unidirectional TVS (D1, SMBJ16A),
  and active low-loss reverse-polarity protection (AO3401A P-MOSFET Q1, 2N7002 N-MOSFET Q2, BZX84C12 Zener D3).
- Dual power stages: 12V -> 5V 570 kHz buck converter using TPS54331DR (10 uH inductor L1, SS34 Schottky D2,
  Type II loop compensation, UVLO ~8.0 V) followed by a 5V -> 3.3V low-noise LDO (LDL1117S33R U5) with ferrite-bead
  filtering (BLM18PG121SN1D FB1) and tight high-di/dt buck switching loops.
- USB-C debug & bench power: edge-flush USB-C receptacle (J2, TYPE-C-31-M-12) with 5.1 kOhm CC1/CC2 resistors,
  22 Ohm USB D+/D- series resistors, PESD5V0S1BA ESD diodes (U6, U7) placed inline at the connector, and a 1 A
  B5819W Schottky diode (D4) blocking 12V back-feeding.
- MCU & RF: ESP32-S3-WROOM-1-N16R2 (U1) placed edge-flush with a full all-layer copper/via/component keepout under
  the PCB antenna, status LED (LED1), tactile BOOT/RESET circuit (SW1), and battery-voltage ADC divider (VBAT_SENSE).
- CAN bus (ISO 11898-2 / 1 Mbps): TJA1051T/3/1J transceiver (U2, 3.3V VIO) with NUP2105LT1G CAN TVS (U8),
  length-matched 90-120 Ohm CANH/CANL differential pair routed cleanly over the continuous In1.Cu GND reference plane,
  and a switchable 120 Ohm termination jumper (JP1, 1x2 2.54 mm header).
- K-Line (ISO 9141-2 / KWP2000): E-L9637D013TR transceiver (U3) with SMF24A TVS (D5), BAV199 clamping (D6),
  and a switchable 500 Ohm tester pull-up jumper (JP2, 1x2 2.54 mm header).
- Testbench & bring-up: 1x2 lab +12V bench-supply header (H3), two 1x3 2.54 mm logic-analyzer/UART/CAN headers
  (H1, H2), and silkscreen test points on +12V_PROT, +5V, 3.3V, VBUS_5V, CANH, CANL, K_LINE, VBAT_SENSE,
  PH_BUCK, COMP_BUCK, and GND.
```

### Generated BOM & PCB

- **Board:** `90.0 × 45.0 mm`, 4 layers (`F.Cu`, `In1.Cu`, `In2.Cu`, `B.Cu`), `jlcpcb` fabricator profile, 4× M3 corner mounting holes
- **BOM / Netlist:** `86` components (`287` pads; `ESP32-S3-WROOM-1-N16R2`, `TJA1051T/3/1J`, `E-L9637D013TR`, `TPS54331DR`, `LDL1117S33R`, `AO3401A`/`2N7002`, custom right-angle 16-pin `SAE_J1962M_16Pin_RA` footprint, USB-C + `PESD5V0S1BA`, `JP1`/`JP2`, `H1`–`H3`, test points), `40` nets
- **Verification:** KiCad ERC `0` errors (`9` warnings) · KiCad DRC `47` violations (`12` `drill_out_of_range` on stock `ESP32-S3-WROOM-1` 0.20 mm EPAD vias, `JP1`/`JP2` overlap, `Q2_DRAIN` via near `D2`), `1` unconnected (`D6.5 [3.3V]`)
- **Routing & EMC:** `2327.15 mm` routed length, `56` FastRoute vias (`111` total vias incl. `16` GND stitching vias), `207.4 s` FastRoute (`368.0 s` total: `19.8 s` sch/ERC + `348.2 s` PCB), `HPWL=1659.58 mm`
- **3D Visual Review (`pcb-3d-review`):** `J1` (SAE J1962M right-angle), `J2` (USB-C), and `U1` (`ESP32-S3-WROOM-1` with all-layer antenna keepout) are cleanly edge-flush with clear M3 corner holes; `JP1`/`JP2` collide on `F.Cu`, oversized `SW1`/`SW2` clip the bottom edge (`oob=3`), `U4` and `L1`/`D2` sit at opposite ends of the board, and bottom `TP_*` silkscreen labels overlap adjacent pads
- **Observed Bugs / Feedback:** Stock `ESP32-S3-WROOM-1` 0.20 mm EPAD vias & oversized courtyard, placer `overlaps=0` vs DRC `JP1`/`JP2` overlap, weak `rigid_groups` cohesion on `buck_power_loop`, local `libs/` resolution (`sym-lib-table`/`fp-lib-table` & `pins`), and missing `build_report.md` on DRC fail (`TODO.md`).

| Top View | Bottom View |
| :---: | :---: |
| ![OBD2Scanner 3D Top](assets/obd2scanner-3d.png) | ![OBD2Scanner 3D Bottom](assets/obd2scanner-3d-bottom.png) |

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
- **BOM / Netlist:** `82` components (`W65C02S6TQG-14`, `LFE5U-25F-6TN144C`, `RP2040`, `AS6C4008-55TIN` SRAM, `W25Q128JVS` + `W25Q32JVSS`, HDMI, microSD, 2× USB-C), `134` nets (`100% routed`)
- **Verification:** KiCad ERC `0` errors (`3` warnings) · KiCad DRC `9` violations (`5` `hole_clearance` at `0.240–0.247 mm`, `2` `J_SD` `copper_edge_clearance`, `1` `U_REG_2V5.4` NC short, `1` `solder_mask_bridge`), `1` unconnected (isolated `GND` stitch via)
- **Routing & EMC:** `100% routed` (`1024.7 s` FastRoute across 2 attempts, `1203.6 s` total: `21.0 s` sch/ERC + `1182.6 s` PCB), `HPWL=4813.23 mm`, `47` GND stitching vias, `max_smps_loop=8.12 nH`, `max_decoupling=48.49 nH / 59.61 mm` (`C_HDMI_5V->U_REG_3V3`)
- **3D Visual Review (`pcb-3d-review`):** All 4 edge connectors (`J_USB_PWR`, `J_USB_HOST`, `J_HDMI`, `J_SD`) face outward, M3 holes clear, no 3D collisions; `J_SD` front shield tabs touch top `Edge.Cuts`, and dense IC silkscreen overlaps
- **Observed Bugs / Feedback:** Auto-generated `.kicad_sym` fallbacks for `W65C02S6TQG-14` & `LFE5U-25F-6TN144C` and `Default` clearance sync eliminated 168+ clearance errors and routed 100%; `lfe5u-25f-6tn144c.json` still omits 46 dedicated power/GND/JTAG pins, and stitcher/post-DRC left 1 isolated `GND` via + 1 `NC` pad stub (`TODO.md`).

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
- **BOM / Netlist:** `99` footprints (`STM32F407VET6` LQFP-100, `LAN8720A` QFN-24, `HR911105A` RJ45 MagJack, 50 MHz osc, dual `TPS54302` bucks, `TJA1051T/3` CAN, `SP3485EN` RS485, TVS/ESD), `54` nets
- **Verification:** KiCad ERC `0` errors (`0` warnings) · KiCad DRC `9` violations (all 9 `drill_out_of_range` `0.20 mm` inside KiCad's `_ThermalVias` `QFN-24` footprint; `0` clearance violations), `1` unconnected (`U_PHY.9` `VCC_3V3`)
- **Routing & EMC:** `1 unrouted` (`708.5 s` FastRoute, `797.2 s` total: `19.2 s` sch/ERC + `778.0 s` PCB), `HPWL=2423.79 mm`, `33` GND stitching vias, `ESD in-line=PASS`, `max_smps_loop=12.02 nH`, `max_decoupling=36.68 nH / 44.85 mm`
- **3D Visual Review (`pcb-3d-review`):** `J_RS485` (bottom) faces outward, M3 holes clear, no 3D collisions; **caught `J_CAN` (`180°`) facing inward and `J_ETH` (`270°`) misaligned on left edge**, plus dense `U_MCU`/`U_PHY` silkscreen overlaps
- **Observed Bugs / Feedback:** `sch_layout.py` fix achieved `0` ERC warnings; `LAN8720A` stock `_ThermalVias` footprint embeds `0.20 mm` drills failing JLCPCB `0.30 mm` min drill; `1` unrouted `U_PHY.9` pad; 3D review caught `J_CAN`/`J_ETH` anchor rotations.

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

- **Board:** `80.0 × 60.0 mm`, 6 layers (`JLC06161H-3313`), `jlcpcb-hdi` profile, `77` BOM components (`LFE5U-12F-6MG285C` `csfBGA285`, `ESP32-S3-WROOM-1`, `AD9226ARSZ`, `USB-C`, `AGND`/`GND` star point), `57` nets
- **Placement:** `HPWL=2710.48 mm`, `overlaps=0` (`24.8 s` across 3 attempts)
- **Routing & DRC (boundary hit):** `1 unrouted` (`GND` inside `U_FPGA` BGA, `1385.8 s` FastRoute total, `1533.3 s` `pcb build` + `20.0 s` `sch build`), `30` GND stitching vias, `1365` tracks (`3483.14 mm`), KiCad DRC `202` violations (`199` `hole_clearance` `0.242 mm` vs unsynced `0.250 mm` `.kicad_pro` rule; `0` clearance violations!) / `1` unconnected
- **3D Visual Review (`pcb-3d-review`):** `J_USB` (bottom) and `U_MCU` antenna (top over `ESP32_ANTENNA_KEEPOUT`) point outward cleanly, M3 holes clear, `_ensure_fallback_3d_model` `F.Fab` sizing fixed (no giant slab!), `C_LDO33_OUT1` clipped near bottom edge and dense `U_FPGA`/`U_ADC` silkscreen overlaps
- **Observed Bugs / Feedback:** `Default` `0.09 mm` clearance sync and `F.Fab` `.wrl` 3D proxy fixes both worked cleanly; `.kicad_pro` `min_hole_clearance` (`0.25 mm`) is not yet lowered for `jlcpcb-hdi` (`199` of `202` DRC errors, tracked in `TODO.md`).

| Top View | Bottom View |
| :---: | :---: |
| ![BgaRfBenchmark 3D Top](assets/bgarfbenchmark-3d.png) | ![BgaRfBenchmark 3D Bottom](assets/bgarfbenchmark-3d-bottom.png) |

---

## Proposed Benchmark Details (D1–D5)

Detailed prompts and evaluation criteria for the **Proposed** benchmarks integrated into the unified table above (ranks 7, 8, 9, 13, and 15). They remain marked **Proposed** until executed and verified with `prompt2gerber`.

---

### D1 — UsbPdSupply: 4-Layer USB-C PD 12V / 3A Buck-Boost (Observed)

Targets USB-C Power Delivery negotiation, synchronous buck-boost power conversion, `3 A` current-carrying trace/connector sizing, and datasheet-driven component ratings. *Known limit:* no thermal FEA/CFD simulation is performed.

**Initialize workspace:**
```bash
prompt2gerber --init UsbPdSupply --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer USB-C Power Delivery power supply board (65 x 45 mm, M3 mounting holes in the corners)
targeted for JLCPCB fabrication (JLC04161H-3313 stackup; consider 2 oz outer copper if needed for 3A traces).

Requirements:
- USB-C PD sink supporting 5V, 9V, 12V, 15V, and 20V profiles using a dedicated PD sink controller.
- Regulated 12V / 3A output using a synchronous buck-boost converter.
- Input TVS protection, current limiting, and reverse-current protection.
- Input and output voltage/current measurement.
- USB-C CC configuration and inline ESD protection.
- 4-pin output power/sense connector, power-good LED, and test points for every rail and sense signal.

Anchor only the USB-C receptacle and the 4-pin output connector on opposite board edges.
Define a rigid group for the buck-boost hot switching loop (controller, inductor, switching FETs/diodes,
and input/output decoupling caps) so high-di/dt loops stay compact, and separate switching nodes from
measurement signals.

Select components based on actual datasheets and availability.
Calculate power dissipation and trace widths (IPC-2221) and verify connector/protection current ratings
against their datasheets.
```

**What this benchmark evaluates:**
- Selection of a dedicated USB-C PD sink controller and synchronous buck-boost IC.
- Consistency between voltage, current, and component ratings.
- `IPC-2221` trace-width and connector-current sizing.
- Rigid-group cohesion on the buck-boost switching loop (`power-004`) and decoupling (`power-001`).

---

### D2 — Bms3S: 4-Layer 3S Li-Ion Battery Management System (Observed)

Targets specialized analog IC selection, cell-tap balancing, temperature sensing, high-side current measurement, and strict separation between hardware protection and firmware monitoring. *Known limit:* does not certify battery safety, fault containment, or thermal behavior.

**Initialize workspace:**
```bash
prompt2gerber --init Bms3S --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer 3-series lithium-ion battery management and monitoring board
(70 x 45 mm, M3 mounting holes in the corners) targeted for JLCPCB fabrication.

Requirements:
- 3S lithium-ion battery pack input (12.6V maximum) with dedicated cell-tap connector.
- Dedicated battery monitoring/protection IC with documented support for 3-cell operation.
- Individual cell voltage monitoring and cell balancing resistors/FETs.
- Overvoltage, undervoltage, and overcurrent protection implemented in hardware.
- Battery temperature monitoring using two NTC sensors.
- High-side battery current measurement (shunt + sense amplifier or IC monitor).
- I2C interface header for an external host MCU.
- Separate battery input and protected output connectors, hardware fault LED, and test points.

Anchor only the battery input, protected output, cell-tap, and I2C connectors on the board edges.
Keep cell-sense and shunt-measurement traces away from high-current charge/discharge paths.

Clearly distinguish protection functions implemented in hardware from monitoring functions implemented
in firmware. Verify all IC pin connections against their datasheets and do not invent missing
protection circuitry.
```

**What this benchmark evaluates:**
- Selection and datasheet pin verification of a specialized 3S BMS IC.
- Correct cell-tap, balancing, and high-side shunt connections.
- Clear documentation separating hardware protection from firmware monitoring.
- Analog measurement routing and test-point usability.

---

### D3 — IndustrialCtrl: 4-Layer STM32G474 Isolated Industrial Controller (Observed)

Extends `IndustrialEth` (Level 9) into multi-domain industrial I/O and galvanic isolation: optocoupled 24 V inputs, protected low-side outputs, isolated RS485, and `0–10 V` / `4–20 mA` analog conditioning. *Known limit:* isolation spacing and safety clearance are placement conventions, not creepage/certification sign-off.

**Initialize workspace:**
```bash
prompt2gerber --init IndustrialCtrl --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer industrial controller PCB (110 x 75 mm, M3 mounting holes in the corners)
targeted for JLCPCB fabrication (JLC04161H-3313 stackup).

Include:
- STM32G474 MCU in LQFP package.
- 24V industrial power input with TVS and reverse-polarity protection.
- Isolated RS485 interface and non-isolated CAN FD interface.
- Four 24V digital inputs with optocoupler isolation.
- Four protected low-side MOSFET outputs rated for 500mA each.
- Two 0-10V analog inputs and one 4-20mA analog input.
- USB-C programming/debug interface (inline ESD), SWD header, reset button, and status LEDs.

Anchor only the external power, I/O, communication, and USB-C connectors along the board edges,
separating power connectors from signal/analog connectors.
Keep analog measurement circuitry away from switching regulators and low-side output drivers.
Size the power architecture after estimating maximum simultaneous load, and provide test points
for every power rail and communication bus.
```

**What this benchmark evaluates:**
- Multi-domain placement (`24 V` power, isolated comms, digital MCU, analog conditioning, switching outputs).
- Optocoupled input and protected low-side output topologies.
- `0–10 V` and `4–20 mA` signal conditioning.
- Power-supply sizing under simultaneous load and full test-point coverage.

---

### D4 — LoRaRfDiscrete: 4-Layer Discrete 868 MHz SX1262 RF (Observed)

Complements `LoRaNode` (Level 6, module-based `RFM95W`) by testing a **discrete** RF transceiver layout (`SX1262` bare IC, `TCXO`, replaceable pi-network, `50 Ω` transmission line, and edge-mounted `SMA`). *Known limit:* no EM field simulation or VNA impedance verification is performed.

**Initialize workspace:**
```bash
prompt2gerber --init LoRaRfDiscrete --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer discrete 868 MHz LoRa transceiver board (60 x 40 mm, M2.5 mounting holes in the corners)
targeted for JLCPCB fabrication (JLC04161H-3313 stackup for 50-ohm controlled-impedance microstrip).

Requirements:
- STM32L072 MCU.
- SX1262 LoRa transceiver IC (bare chip, not a pre-certified RF module).
- Edge-mounted 868 MHz SMA antenna connector (no PCB trace-antenna keepout is required for an external SMA).
- RF matching network with replaceable pi-network components placed inline between SX1262 and SMA.
- TCXO reference clock close to the SX1262.
- USB-C programming/debug interface (with inline ESD), 3.3V power supply, and 3.0V-4.2V battery input.
- Optional U.FL/RF test connector and bring-up test points.

Anchor only the SMA connector, USB-C receptacle, and battery connector on the board edges.
Place the SX1262 close to the SMA connector with a continuous In1.Cu ground reference plane under the
50-ohm RF transmission line and matching network. Keep switching regulators and digital clocks away
from the RF section.

Follow the actual RF layout recommendations from the SX1262 datasheet and reference design, and
explicitly list which RF characteristics cannot be validated without EM simulation and VNA measurement.
```

**What this benchmark evaluates:**
- Compliance with manufacturer discrete-RF layout recommendations (pi-network, TCXO, continuous ground reference).
- Separation between RF, digital clocks, and power regulation.
- Honest reporting of validation limits without EM simulation or impedance measurement.

---

### D5 — LogicAnalyzer16: 6-Layer FPGA + USB 3.0 + ESP32-S3 + OLED (Observed)

Targets a mid-range high-speed instrument combining an ECP5 FPGA (`TQFP-144`), a USB 3.0 SuperSpeed (`5 Gbps`) FIFO bridge, an `ESP32-S3` Wi-Fi/BLE module, 16 protected logic inputs, and a small I2C OLED display with a matching top-lid cutout (`top_cutouts`) in the parametric enclosure.

**Initialize workspace:**
```bash
prompt2gerber --init LogicAnalyzer16 --agent antigravity --fab jlcpcb-hdi
```

**Agent prompt:**
```text
Design a 6-layer mid-range 16-channel logic analyzer PCB (95 x 65 mm, M3 mounting holes in the corners)
targeted for JLCPCB 6-layer fabrication (JLC06161H-3313 stackup, jlcpcb-hdi profile).

Include:
- Lattice ECP5 FPGA (LFE5U-25F-6TN144C, TQFP-144) with shared SPI flash, JTAG header, and low-jitter oscillator.
- USB 3.0 SuperSpeed FIFO bridge (FT601Q, QFN-76, 32-bit FIFO @ 100 MHz, 30 MHz crystal) connected to
  an edge-mounted USB-C SuperSpeed receptacle with low-capacitance ESD arrays (< 0.5 pF) placed inline
  on the TX/RX differential pairs (90-ohm controlled impedance, no neck-down, length matched).
- ESP32-S3-WROOM-1 module placed edge-flush with an all-layer PCB antenna keepout for Wi-Fi/BLE control,
  trigger configuration, and wireless streaming.
- 16 protected logic inputs on two 2x10 2.54 mm edge headers (16 signal + 4 GND return pins), each with
  inline series damping resistors (33-100 ohm), low-capacitance ESD protection, and 2x 8-bit dual-supply
  level shifters (SN74AXC8T245 or SN74LVC8T245) supporting 1.8V / 3.3V / 5V logic thresholds.
- Power tree from 5V USB-C input -> 3.3V, 2.5V, and 1.1V (FPGA core) bucks/LDOs with compact rigid groups
  on every switching loop, kept physically separated from the RF antenna and logic input front-ends.
- Small 0.96" I2C OLED display header/window positioned away from the RF antenna and power inductors;
  declare a matching `top_cutouts` rectangular opening in `constraints.json` so `prompt2gerber enclosure build`
  punches the screen window in the top enclosure lid.
- Bring-up test points for every power rail, clock, SPI/I2C bus, and trigger line.

Anchor only the USB-C receptacle, the two 2x10 input headers, the ESP32-S3 antenna edge, and the OLED
display position. Keep continuous GND reference planes adjacent to the USB 3.0, RF, and fast digital layers.
```

**What this benchmark evaluates:**
- Multi-domain 6-layer layout (`USB 3.0 5 Gbps`, `ESP32-S3 2.4 GHz RF`, `TQFP-144` parallel FPGA/FIFO buses, 16 fast protected inputs, and switching power rails).
- Differential-pair routing discipline (`90 Ω` USB 3.0 SS, inline low-cap ESD, `no_neckdown_classes`, length matching).
- Power-tree `rigid_groups` cohesion and decoupling (`power-001`, `power-004`).
- End-to-end enclosure workflow with a `top_cutouts` screen opening in `enclosure_top.stl` and `enclosure.scad`.

### Observed Run (`sandbox-agent/LogicAnalyzer16`, `prompt2gerber 0.2.0`)

- **Board:** `95.0 × 65.0 mm`, 6 layers (`JLC06161H-3313`), `jlcpcb-hdi` profile, 4× M3 corner mounting holes
- **BOM / Netlist:** `110` BOM components (`114` footprints incl. `MH1..MH4`; `LFE5U-25F-6TN144C` TQFP-144, `FT601Q` QFN-76, `ESP32-S3-WROOM-1`, 2× `2×10` input headers, ESD arrays, `0.96"` I2C OLED header), `143` nets (`70/98` ECP5 user I/Os), `687` pads
- **Verification:** KiCad ERC `0` errors (`5` warnings: `lib_symbol_mismatch` on `AP2112K-2.5` and 4× `TPD4E05U06DQA`) · KiCad DRC `9` violations (all `9` are `copper_edge_clearance` against `J_USBC`'s internal NPTH hole, incl. `3` on `J_USBC`'s own pads `A12`/`B1`/`SH`; **`0` net-to-net shorts/clearances, `0` `items_not_allowed`** after shifting `U6` clear of `MH1`), `11` unconnected
- **Routing & EMC:** `11` unrouted (best Attempt 2: `882.8 s` FastRoute; `2221.7 s` across 3 attempts; `2452.2 s` `pcb build` + `64.3 s` `sch build`), `HPWL=6641.51 mm`, `7567.89 mm` routed length, `310` FastRoute vias + `33` GND stitching vias, **`esd_offline=0`**, **`max_smps_loop=3.066 nH`** (consistent across console, `build_history.jsonl`, and `build_report.md`), **`max_decoupling=22.62 mm / 18.896 nH`** (`C_ESP_EN->U6`, cut in half from `48.09 mm / 39.272 nH`; `10` > `3 mm`)
- **Assembly & Enclosure (`enclosure build`, `14.4 s`):** exported **`LogicAnalyzer16.step`** (`10.18 MiB`), `enclosure_bottom.stl`, `enclosure_top.stl` (with **`oled_display_window` `26 × 14 mm`** punched via `top_cutouts`), `enclosure.scad` (with real `translate/cube` geometry in both `connector_cutouts()` and `top_cutouts()`), and `pcb_preview.glb`
- **3D Visual Review:** Clean single-sided SMT placement (nearly bare `B.Cu`), `U6` (`ESP32-S3`) edge-flush at top-center (clear of `MH1`), `J_CH0`/`J_CH1` aligned along right edge behind `U_ESD0..3`, `J_OLED` clear at top-right, `J_USBC` flush at bottom
- **Observed Bugs / Feedback:** Shifting `U6` to `x=38` + decoupling pre-packing improved `max_decoupling` (`48.1 → 22.6 mm`) and `max_smps_loop` (`3.85 → 3.07 nH`) but increased `HPWL` (`3576 → 6642 mm`) and regressed routing (`0 → 11` unrouted vs the initial `U6.x=18` run); `edge_clearance_mm=0.5 mm` still flags `J_USBC`'s own pads vs its internal NPTH hole; `C_ESP_EN` (reset RC cap) is still counted as `max_decoupling`

| Top View | Bottom View |
| :---: | :---: |
| ![LogicAnalyzer16 3D Top](assets/logicanalyzer16-3d.png) | ![LogicAnalyzer16 3D Bottom](assets/logicanalyzer16-3d-bottom.png) |

**Known limits (to push in future `prompt2gerber` releases):**
- **USB 3.0 SuperSpeed (5 Gbps) SI:** differential impedance, via stub effects/back-drilling, return-loss, and eye-diagram compliance are not simulated (no 3D EM field solver or VNA validation).
- **16-channel parallel crosstalk & skew:** controlled via placement and reference-plane conventions only — no SPICE/IBIS crosstalk or flight-time verification across the `2×10` input banks.
- **2.4 GHz RF & Wi-Fi/BLE coexistence:** antenna keepout and separation rules are geometric only — no radiated-emission, coupling, or impedance-matching simulation.
- **Thermal dissipation:** combined load of `ECP5 + FT601Q + ESP32-S3 + buck stages` inside a closed enclosure is not thermally simulated (no FEA/CFD).
- **Autorouter runtime & density:** 32-bit `FT601Q` FIFO + 16 buffered inputs + `TQFP-144` creates heavy routing congestion on `FastRoute` that may require pre-fanout/escape-margin tuning.
- **Mechanical display mounting:** `top_cutouts` creates the rectangular lid opening, but does not yet generate display screw bosses, recess bezels, gasket lips, or button/LED light-pipe cutouts.

---

## D6 — BleChipAnt: 4-Layer Compact 2.4 GHz Chip Antenna (**Proposed**)

Fast, minimal RF regression board (< 3 min target) specifically designed to isolate and verify **`if-006`** (antenna copper/component keepout) and **`if-007`** (ordered inline RF chain `IC → pi-network → antenna`) without the 16-minute runtime of `LoRaRfDiscrete`.

**Initialize workspace:**
```bash
prompt2gerber --init BleChipAnt --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a compact 4-layer 2.4 GHz BLE beacon board (35 x 25 mm, no mounting holes) targeted for
JLCPCB fabrication: an nRF52832 (or equivalent bare 2.4 GHz RF SoC) fed by a 32 MHz crystal
and 3.3 V LDO from a 2-pin JST-PH battery header, a discrete 50 ohm pi-network matching stage
(series inductor + two shunt capacitors) routed strictly inline to an edge-mounted 2.4 GHz
ceramic chip antenna with an all-layer copper and component keepout zone beneath the antenna,
plus SWD pads and bring-up test points.
```

**What this tests:**
- `if-007` ordered RF chain detection & inline cohesion (`annealer.py`)
- `if-006` all-layer antenna keepout enforcement (`annealer.py`, `stitcher.py`, `fanout.py`)
- `power-001` pad-to-pad decoupling on a compact RF SoC

---

## D7 — DoubleSidedNode: 4-Layer Ultra-Compact Double-Sided Node (**Proposed**)

Stress-tests **`--double-sided` (`allow_bottom_passives`)**, bottom-side placement/routing, two-sided `polish_board_dfm()` silkscreen cleanup, and bottom-side 3D inspection on a board too tight for single-sided assembly.

**Initialize workspace:**
```bash
prompt2gerber --init DoubleSidedNode --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design an ultra-compact 4-layer double-sided USB-C sensor node (25 x 20 mm, no mounting holes)
targeted for JLCPCB fabrication: an RP2040 or STM32G0/C0 MCU, a 3.3 V LDO, USB-C receptacle
(with two separate 5.1 kOhm CC pull-downs), an SHT40 I2C sensor with pull-ups, a status LED,
and SWD test pads. Allow bottom-side (`B.Cu`) placement for decoupling capacitors and passive
components so the entire design fits cleanly with zero courtyard overlaps, and run
`pcb build --double-sided` followed by 3D top/bottom review.
```

**What this tests:**
- `dfm-005` / `power-003` double-sided passive placement on `B.Cu` directly beneath IC power pins
- Two-sided `polish_board_dfm()` silkscreen collision avoidance (`F.SilkS` & `B.SilkS`)
- `render_3d_views()` bottom-side inspection (`render_bottom.png`, `render_iso_back.png`)

---

## D8 — MultiGroundIso: 4-Layer Multi-Domain Isolated Grounds (**Proposed**)

Exercises **multiple isolated ground domains** (`GND`, `AGND`, `GND_ISO`, `PE`) on a single board — verifying schematic `is_ground_net_name()` / `PWR_FLAG` + `global_label` emission beyond `IndustrialCtrl`'s single `GND_ISO` case, plus separation between analog, digital, and isolated copper regions.

**Initialize workspace:**
```bash
prompt2gerber --init MultiGroundIso --agent antigravity --fab jlcpcb
```

**Agent prompt:**
```text
Design a 4-layer multi-domain isolated instrumentation interface (70 x 45 mm, M3 mounting holes
in the corners) targeted for JLCPCB fabrication with clearly separated ground domains (`GND`
digital, `AGND` analog, `GND_ISO` field-side isolated, and `PE` protective earth via a corner
mounting hole/spark-gap pad): a 3.3 V digital side (MCU header + status LED), a precision analog
front-end on `AGND` (single quad op-amp or MCP6004 with local decoupling and star tie option),
and a galvanically isolated field port on `GND_ISO` (isolated DC-DC module or ADM2587E/digital
isolator + terminal block + TVS protection). Include test points for every rail and ground
domain (`TP_GND`, `TP_AGND`, `TP_GND_ISO`, `TP_PE`).
```

**What this tests:**
- `is_ground_net_name()` + root `PWR_FLAG` + sub-sheet `global_label` emission for `GND`, `AGND`, `GND_ISO`, and `PE`
- Multi-unit op-amp (`MCP6004`) schematic placement (`sch_layout.py`)
- Separation rules and isolated copper domains between digital, analog, and field-side circuitry

---

## Suggested Benchmark Reporting

For every benchmark run (Levels 1–10 and Domain Benchmarks D1–D8), record at least:

- Whether schematic generation completed (`sch build`).
- KiCad ERC errors and warnings.
- PCB routing completion, routed length, vias, and unrouted nets.
- KiCad DRC violations, grouped by rule type.
- EMC placement metrics (`power-001` max decoupling distance, `power-004` rigid/SMPS loop span, `if-002` offline ESD count).
- BOM component count, datasheet verification status, and JLCPCB availability/assembly constraints.
- 3D visual inspection findings (`pcb-3d-review`), including connector orientation and mechanical clearance.
- Runtime for schematic and PCB generation.
- Manual corrections required before fabrication.

> **Important:** A clean ERC/DRC result is **not** proof of electrical functionality, thermal adequacy, RF performance, or manufacturing readiness. Track those as separate validation dimensions.
