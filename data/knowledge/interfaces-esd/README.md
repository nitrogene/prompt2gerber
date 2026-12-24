# Interfaces, ESD & RF Protection (`interfaces-esd`)

Self-contained rules for USB-C, ESD/TVS selection and layout, HDMI TMDS, I2C, and RF/antenna keepouts.

---

## `if-001` — USB-C Sink CC Configuration

- **Context / Why:** USB-C hosts detect device attachment and advertise `5 V` current capability (`500 mA / 1.5 A / 3.0 A`) by sensing the `Rd` pull-down voltage on `CC1` or `CC2`. Active e-marked cables place a `~1 kOhm` `Ra` pull-down on the unused CC pin (`VCONN`).
- **Rule:**
  - Place a **separate `5.1 kOhm (1%)` `Rd` pull-down resistor on `CC1` to `GND` and a separate `5.1 kOhm (1%)` `Rd` on `CC2` to `GND`**.
  - **Never** tie `CC1` and `CC2` together to a single shared `5.1 kOhm` resistor — an e-marked cable's `Ra` will parallel `Rd`, dropping the voltage below the valid `Rd` window and preventing `5 V` VBUS turn-on.
  - For a USB-C Host port (source), place `56 kOhm` (default `500 mA`), `22 kOhm` (`1.5 A`), or `10 kOhm` (`3.0 A`) `Rp` pull-ups to `5 V` (or `3.3 V` per USB-C spec tables) on each CC pin.
- **`prompt2gerber` Mapping:** Verify two distinct `R_CC1`, `R_CC2` resistors in `netlist.json` before `sch build`.

---

## `if-002` — ESD TVS Selection & Low-Inductance Placement (IEC 61000-4-2)

- **Context / Why:** At IEC 61000-4-2 Level 4 (`8 kV` contact, `~30 A/ns` rise), even **`1 nH` of ground or stub inductance adds `~30 V` of overshoot** (`V = L * dI/dt`) at the protected IC pin, destroying silicon even when the TVS diode itself clamps properly.
- **Rule & Thresholds:**
  - **Voltage rating:** Select `V_RWM >= max_signal_voltage` (including tolerances; `V_RWM` is the standoff parameter, not `V_BR`). Keep `V_CLAMP` at peak ESD current + `L * dI/dt` below the IC pin's absolute maximum rating.
  - **Polarity:** Use **unidirectional** TVS for always-positive rails (`VBUS`, `3.3 V` GPIO) and **bidirectional** TVS for signals that swing negative relative to `GND` (`RS-485`, `CAN`, analog audio).
  - **Capacitance budget:** `< 4.0 pF` per line for USB 2.0 (`480 Mbps`), `< 0.5 pF` for `5 Gbps/lane` (USB 3.x / HDMI 1.4/2.0), `< 0.3 pF` for `10 Gbps/lane`.
  - **Layout (zero-stub rule):** Route strictly **Connector pin -> TVS pad -> IC pin** (never branch off a T-stub to the TVS), place the TVS immediately next to the connector, and tie TVS `GND` to `In1.Cu` using **multiple short vias**.
- **`prompt2gerber` Mapping:** Anchor or group TVS arrays directly behind external connectors (`manifest.json -> rigid_groups`).

---

## `if-003` — USB-C 20 V Fault Tolerance & VBUS Current Limiting

- **Context / Why:** Mechanical pin pitch on USB-C receptacles (`0.5 mm`) makes accidental `VBUS`-to-`CC` or `VBUS`-to-`D+/D-` shorts during angled insertion a common failure mode; USB-PD chargers can present up to `20 V`.
- **Rule:**
  - If the port may encounter `20 V` USB-PD adapters, protect `CC` (and `SBU`/`D+/D-` if exposed) with `>= 22–24 V` DC-tolerant protectors.
  - On USB Host ports (`5 V` output), always place a **current-limited high-side power switch** (e.g., `TPS2051` / `TPS2052`, `500 mA` limit + `~FLT` flag + `>= 120 uF` bulk output cap per USB spec) between `5 V` and `VBUS_HOST`.

---

## `if-004` — HDMI TMDS Differential Routing & Layer Policy

- **Context / Why:** HDMI carries 4 high-speed `100 ohm` differential pairs (`TMDS_CLK+/-`, `D0+/-`, `D1+/-`, `D2+/-`) plus `DDC` (`I2C`), `CEC`, and `HPD`. Over-constraining all 4 pairs to `F.Cu` only on dense `TQFP-144` / `BGA` FPGAs can cause unroutable pin-escape crossovers (`cal-003`).
- **Rule & Decision:**
  - Declare all 4 TMDS pairs in `constraints.json -> differential_pairs` (`gap_mm`, `skew_mm <= 0.5–1.0 mm`) and add their class to `no_neckdown_classes`.
  - Place `100 ohm` ESD array (`< 0.5 pF` per line) inline right behind the HDMI Type-A connector.
  - **Layer policy:** Use `layers: ["F.Cu"]` when FPGA pinout aligns cleanly with the HDMI connector; on dense `TQFP-144` / `BGA` boards where pairs must cross at the package escape, allow `layers: ["F.Cu", "B.Cu"]` (both adjacent to `In1.Cu`/`In2.Cu` planes with return stitching vias) so FastRoute does not block.

---

## `if-005` — I2C Pull-Ups & Bus Capacitance

- **Context / Why:** I2C is open-drain (`SDA`, `SCL`); weak pull-ups round off rising edges beyond spec when bus capacitance grows, while overly strong pull-ups exceed driver sink current (`3 mA` standard) and raise `V_OL`.
- **Rule & Sizing:**
  - **Standard Mode (`100 kHz`, `tr <= 1000 ns`, `Cb <= 400 pF`):** `4.7–10 kOhm` pull-ups to `3.3 V`.
  - **Fast Mode (`400 kHz`, `tr <= 300 ns`, `Cb <= 400 pF`):** `2.2–4.7 kOhm` pull-ups (`Rp_min = (VDD - V_OL_max) / I_OL`, `Rp_max = tr / (0.8473 * Cb)`).
  - Place **one** set of pull-up resistors per I2C bus segment (do not duplicate pull-ups on every breakout module).

---

## `if-006` — RF / Antenna Keepout Zones

- **Context / Why:** Copper pours, ground planes, or metal components beneath or beside a PCB/chip antenna detune the resonant frequency, absorb radiated power, and collapse wireless range.
- **Rule & Placement:**
  - Position Wi-Fi/BLE/Zigbee modules (e.g., ESP32) on the board perimeter with the antenna protruding over or flush with the board edge.
  - Enforce an **all-layer copper and component keepout** (`keepout_zones`) beneath and around the antenna clearance zone per the module's datasheet.
- **`prompt2gerber` Mapping:** Add the module to `constraints.json -> anchors` and define the antenna keepout in `constraints.json -> keepout_zones` (automatically respected by `annealer.py` and `stitcher.py`).

---

## `if-007` — Discrete RF 50 Ω Signal-Chain Inline Layout

- **Context / Why:** On discrete RF front-ends (e.g., `SX1262 -> RF switch -> pi-network matching -> SMA/U.FL`), backtracking traces, long hops, or shunt matching components placed out of sequence add insertion loss, impedance discontinuities, and unwanted coupling to adjacent digital nets.
- **Rule & Placement:**
  - Keep the RF signal chain **strictly ordered and collinear** from the transceiver IC through the RF switch/balun and matching/pi-network passives to the edge RF connector (`SMA`/`U.FL`), avoiding detours and crossovers.
  - Keep consecutive stage-to-stage spacing compact (`<= 6.0 mm` center-to-center where package geometry permits) and anchor the RF connector on the board perimeter.
- **`prompt2gerber` Mapping:** `annealer.py` detects ordered RF chains from RF-named nets (`RF_`, `ANT`, `RFO`, `RFI`, `TX`, `RX`, `MATCH`, `BALUN`, `PI_`) terminating at an RF connector (`SMA`/`U.FL`/`COAX`) and penalizes detour, order violations (`in_line_path_metrics()`), and oversized hops (`max_segment_mm`). Zero cost on boards without RF chains.
