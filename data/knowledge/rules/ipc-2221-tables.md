# IPC-2221 Reference Tables

> **Note:** Tables are widely published engineering approximations of IPC-2221B / IPC-2152 guidelines.

## Table 6-1: Minimum Electrical Clearance (Creepage)

| Peak Voltage (V) | Bare Board (mm) | Conformal Coated (mm) | Sea Level (mm) |
|---:|---:|---:|---:|
| 0–15 | 0.10 | 0.05 | 0.10 |
| 16–30 | 0.10 | 0.05 | 0.10 |
| 31–50 | 0.60 | 0.13 | 0.60 |
| 51–100 | 0.60 | 0.13 | 0.60 |
| 101–150 | 0.60 | 0.40 | 0.60 |
| 151–170 | 1.25 | 0.40 | 1.25 |
| 171–250 | 1.25 | 0.40 | 1.25 |
| 251–300 | 1.25 | 0.40 | 1.25 |
| 301–500 | 2.50 | 0.80 | 2.50 |
| 501–750 | 5.00 (est.) | >= 0.80 | >= 2.50 |

---

## Section 6.2: Copper Trace Current Capacity

### External Layer — 1 oz Copper (`35 um`)

| Trace Width | 10°C Rise | 20°C Rise | 30°C Rise | 45°C Rise |
|---:|---:|---:|---:|---:|
| `0.25 mm` (10 mil) | 0.5 A | 0.7 A | 0.9 A | 1.1 A |
| `0.50 mm` (20 mil) | 1.0 A | 1.4 A | 1.7 A | 2.0 A |
| `1.00 mm` (40 mil) | 1.7 A | 2.3 A | 2.8 A | 3.4 A |
| `1.50 mm` (60 mil) | 2.3 A | 3.2 A | 3.8 A | 4.7 A |
| `2.00 mm` (80 mil) | 2.8 A | 3.9 A | 4.7 A | 5.7 A |
| `3.00 mm` (120 mil) | 3.9 A | 5.4 A | 6.5 A | 7.9 A |
| `5.00 mm` (200 mil) | 5.8 A | 8.0 A | 9.7 A | 11.8 A |

### Internal Layer — 1 oz Copper (`35 um`)

| Trace Width | 10°C Rise | 20°C Rise | 30°C Rise | 45°C Rise |
|---:|---:|---:|---:|---:|
| `0.25 mm` (10 mil) | 0.3 A | 0.4 A | 0.5 A | 0.6 A |
| `0.50 mm` (20 mil) | 0.5 A | 0.7 A | 0.9 A | 1.1 A |
| `1.00 mm` (40 mil) | 0.9 A | 1.2 A | 1.5 A | 1.8 A |
| `1.50 mm` (60 mil) | 1.2 A | 1.7 A | 2.0 A | 2.5 A |
| `2.00 mm` (80 mil) | 1.5 A | 2.1 A | 2.5 A | 3.0 A |
| `3.00 mm` (120 mil) | 2.1 A | 2.9 A | 3.4 A | 4.2 A |

> **4-layer standard note:** Internal layers (`In1.Cu`, `In2.Cu`) on standard 4L JLCPCB/PCBWay stackups default to **`0.5 oz` (`17.5 um`)**, which reduces capacity further vs. `1 oz` internal tables.

### External Layer — 2 oz Copper (`70 um`)

| Trace Width | 10°C Rise | 20°C Rise | 30°C Rise |
|---:|---:|---:|---:|
| `0.25 mm` (10 mil) | 0.8 A | 1.1 A | 1.4 A |
| `0.50 mm` (20 mil) | 1.6 A | 2.2 A | 2.7 A |
| `1.00 mm` (40 mil) | 2.7 A | 3.7 A | 4.5 A |
| `2.00 mm` (80 mil) | 4.5 A | 6.2 A | 7.5 A |
