# Effective Prompt Examples

When working with `prompt2gerber` (either via an IDE agent after `prompt2gerber --init` or via `prompt2gerber generate`), the best prompts focus on **functional intent, reliability goals, and mechanical constraints** — leaving low-level electrical details (CC resistors, level shifting, decoupling, compensation values, ESD/TVS selection) for the LLM to derive from the reference design and component datasheets.

> **Tip:** You do **not** need to repeat the build workflow (`datasheet-extract`, `prompt2gerber pins`, `sch build`, `pcb build`) in your prompt; the workspace instructions (`AGENTS.md` / `CLAUDE.md`) already enforce it.

---

## 1. Variant of an Existing Open-Hardware PCB (4-Layer Zigbee Controller)

Ideal when adapting an existing KiCad/EasyEDA board to a new MCU/radio while keeping mechanical enclosure compatibility:

```text
I want a hardened 4-layer version of the Forhorse v2 PCB (https://github.com/devildant/acw02_esphome, docs/version_Forhorse.md and PCB/ folder), replacing the Wi-Fi module with a Zigbee-capable ESP32, and keeping only the JST XH AC connector and USB-C.

Match the exact mechanical layout of the Forhorse PCB: same board outline (outline_polygon_mm), same mounting holes, and anchor only USB-C, JST XH, BOOT/RST buttons, and the ESP32 (antenna protruding downward) — leave all other components unanchored for the automated placer.
```

**Why this works well:**
- States the **target architecture** (4-layer, hardened/reliable, Zigbee ESP32, reduced connectors) without micromanaging resistor values or level-shifter part numbers.
- Points to the **exact mechanical source** (`outline_polygon_mm`, mounting holes, connector/antenna orientation) so `constraints.json` matches the enclosure.

---

## 2. Minimal 2-Layer Sensor Breakout

Ideal for simple, low-pin-count boards:

```text
Create a compact 2-layer USB-C I2C temperature and humidity sensor breakout (40 x 25 mm, M2.5 mounting holes in the corners) based on an SHT40 sensor, with a Qwiic/STEMMA QT JST-SH connector, a 3.3V regulator, and a power LED.
```
