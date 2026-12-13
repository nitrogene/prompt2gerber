# PCB Design Knowledge Base (`data/knowledge/`)

Curated, traceable PCB engineering rules for `prompt2gerber` agents and hardware reviews.

## Thematic Modules

| Directory | Prefix | Scope |
|---|---|---|
| [rules/](rules/README.md) | `rules-` | Clearances, trace width/current capacity, annular rings, via aspect ratios, fabricator minimums ([IPC-2221 tables](rules/ipc-2221-tables.md), [fab matrix](rules/fabricator-capabilities.md)) |
| [stackup/](stackup/README.md) | `stackup-` | Layer-count prediction, 2L/4L/6L stackups, transmission lines, reference plane continuity |
| [bga-fanout/](bga-fanout/README.md) | `bga-` | BGA escape rows per signal layer, dog-bone vs. HDI microvias, QFN/BGA fanout order |
| [power/](power/README.md) | `power-` | Decoupling ESL/vias, BGA PDN, SMPS hot loops, IPC-2221/9592 thermal & current derating |
| [si-emc/](si-emc/README.md) | `si-` | Differential pairs, 3W crosstalk rule, return-path continuity, length/skew matching |
| [dfm-assembly/](dfm-assembly/README.md) | `dfm-` | Edge clearances, solder mask bridges, fiducials, silkscreen, PTH/NPTH, thermal reliefs |
| [interfaces-esd/](interfaces-esd/README.md) | `if-` | USB-C CC resistors, ESD TVS placement/inductance, HDMI TMDS, I2C/SPI, RF keepouts |
| [calibration/](calibration/README.md) | `cal-` | Real `prompt2gerber` boards (requirements, layer count, routing/DRC outcomes) |

See [sources.md](sources.md) for the complete provenance table mapping every rule ID to its source URL and standard/revision.
