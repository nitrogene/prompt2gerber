# Fabricator Capabilities Matrix

Published manufacturing minimums for standard prototype processes supported by `prompt2gerber` (`constraints.json -> fabricator_profile`).

| Parameter | JLCPCB Std 2L | JLCPCB Std 4L | PCBWay | OSHPark 2L | OSHPark 4L |
|---|---:|---:|---:|---:|---:|
| **Min Trace Width** | `0.127 mm` (5 mil) | `0.100 mm` (4 mil) | `0.150 mm` (6 mil) | `0.150 mm` (6 mil) | `0.127 mm` (5 mil) |
| **Min Clearance** | `0.127 mm` (5 mil) | `0.100 mm` (4 mil) | `0.150 mm` (6 mil) | `0.150 mm` (6 mil) | `0.127 mm` (5 mil) |
| **Min Via Drill** | `0.300 mm` | `0.200 mm` | `0.200 mm` | `0.254 mm` (10 mil) | `0.254 mm` (10 mil) |
| **Min Annular Ring** | `0.150 mm` (6 mil) | `0.125 mm` (5 mil) | `0.150 mm` (6 mil) | `0.127 mm` (5 mil) | `0.100 mm` (4 mil) |
| **Min Silkscreen Width** | `0.150 mm` | `0.150 mm` | `0.220 mm` | `0.127 mm` (5 mil) | `0.127 mm` (5 mil) |
| **Min Edge Clearance** | `0.300 mm` | `0.250 mm` | `0.300 mm` | `0.381 mm` | `0.381 mm` |

> **`prompt2gerber` Built-in Profiles (`fabricators.py`):**
> `jlcpcb` (`0.127 / 0.127 / 0.30 / 0.45 / 0.30 mm`), `pcbway` (`0.15 / 0.15 / 0.30 / 0.50 / 0.30 mm`), `oshpark` (`0.152 / 0.152 / 0.254 / 0.508 / 0.381 mm`).
