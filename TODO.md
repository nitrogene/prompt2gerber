# TODO

See [README.md](README.md) for current capabilities and [CHANGELOG.md](CHANGELOG.md) for release history.

## Active Backlog

### Component Catalog & Verification
- [ ] **Backfill existing catalog with datasheet citations & reference circuits (`62/103` pin cites, `71/103` SHA-256, `0/103` reference circuits):** First parallel backfill completed (`red=0`, `green=22`, `amber=81`, all `0-pin` entries filled: `tja1051t-3-1j`, `nup2105lt1g`, `ldl1117s33r`, `esp32-s3-wroom-1`; 944 verbatim pin `cite`s added). Remaining:
  - 32 components failed PDF fetch (403/404/HTML/TLS/timeout), incl. `power/ams1117-3.3.json` (`datasheet.lcsc.com` HTML) and `power/ams1117-5.0.json` (`advanced-monolithic.com` TLS failure on Python 3.13 / OpenSSL 3).
  - Fix data mismatches spotted during backfill: `drivers-switches/2n2222a.json` links `P2N2222A-D.PDF` (`1=C,2=B,3=E` vs JSON/KiCad `1=E,2=B,3=C`), `sensors/mpu-6050.json` links the Register Map instead of the datasheet, and `mcu-wireless/esp32-s3-wroom-1.json` mentions "EPAD (pin 42)" in `pcb_guidelines` (Table 3-1 & KiCad use pin 41).
  - Populate structured `reference_circuits` (`0/103`) and finish human `reviewed_by_human` sign-off (`components review` → `approve`).
  - Note: `power/tps54331dr.json` keeps `Regulator_Switching:TPS54331D` (KiCad 10 ships only `TPS54336ADDA`, a different PowerPAD variant).
- [ ] **Verification-status default policy (`--strict-reviewed` / `--allow-unreviewed`):** Switch `--strict-reviewed` (now available as opt-in alongside `build_report.md` / `build_report.json` unreviewed listings) to default-on with `--allow-unreviewed` once catalog definitions and reference blocks are validated via `components verify`.
- [ ] **Live integration test with free-tier supplier providers (`component_providers.py`):** Validate the optional v2 supplier adapters end-to-end against live free-tier/sandbox API keys (Mouser Search API, DigiKey Sandbox `DIGIKEY_SANDBOX=1`, Nexar free tier) and verify real-world pagination, rate limits, and package normalization.
- [ ] **GitHub PR contribution workflow (`components contribute` / `approve --pr`):** Optional contribution flow via `gh` CLI for approved components and missing `.kicad_mod` / `.step` assets from `libs/footprints/` into `data/footprints/`, with official KiCad footprints taking precedence and marking superseded community footprints `deprecated`.
- [ ] **Optional Datasheets.com discovery & lifecycle provider (`component_providers.py`, Phase 3 of `feature.md`):** Add an opt-in, user-API-key read-only provider (`GET /api/v1/search`, Bearer auth) strictly for MPN → manufacturer PDF URL resolution (helping fix the 32 broken/403/404/HTML URLs below) and `lifecycleStatus` (`Active`/`NRND`/`Obsolete`) BOM auditing — never treating aggregator parametric fields as ground truth or redistributing raw API responses.

### Routing
- [ ] **FastRoute `max_time` enforcement on Windows (`BgaRfBenchmark`, `LogicAnalyzer16`):** During local KiCad 10 testing (`test.md` section 4), `fastroute.exe` 0.2.0 with `--multi-start=2 --optimizer-mode=parallel --max-time=240` stalled past `max_time=240s` on **both** 6-layer boards (`BgaRfBenchmark`: Pass 1/24, 654s CPU; `LogicAnalyzer16`: 0 passes after 4m15s, 510s CPU, 401 MB RAM). Direct profiling (`--max-time=45 --multi-start=1 -mp 4 --diagnose`) proved that `--max-time` works; the slowdown on `LogicAnalyzer16` is caused by FastRoute 0.2.0's internal fanout stage (enabled by default) looping indefinitely (`pass #6..#14+: 92-102 SMD pins re-fanned, +0..3 extra vias, never reaching auto-routing), while `BgaRfBenchmark` reports 59 pre-existing `fixed_route` pin/via warnings. Python watchdog timeouts in `pipeline2.py` are now tightened (`attempt_max_time + 90` instead of `max(600, ...)`, and `150s` instead of default `600s` on the `max_time=60` reroute pass).
- [x] **File upstream FastRoute 0.2.0 issue (fanout stagnation loop):** Open an issue on the FastRoute repository for the infinite fanout loop observed on `LogicAnalyzer16.dsn` (`fastroute-0.2.0-windows-x64`, 6 layers, 118 components, 140 nets, 18 fixed traces, 103 pre-placed vias):
  - **Title:** `fanout stage loops indefinitely when re-fanning ~93–102 SMD pins with +0 extra vias (fastroute 0.2.0)`
  - **Repro command:** `fastroute.exe -de LogicAnalyzer16.dsn -do LogicAnalyzer16.ses -mp 4 --multi-start=1 --optimizer-mode=parallel --max-time=45 --diagnose`
  - **Evidence:** After pass #5, fanout repeats every ~2 s (`pass #6: 99 fanouted, 22 not routed, +0 extra vias, ripup costs=600`; `pass #10: 93 fanouted, 21 not routed, +0 extra vias, ripup costs=1000`; `pass #14: 94 fanouted, 21 not routed, +3 extra vias, ripup costs=1400`) and starves auto-routing completely until `--max-time` fires.
  - **Expected:** Stop fanout on stagnation / max pass cap and proceed to auto-routing.
  - **Workaround:** Pass `--router.fanout.enabled=false` when pre-fanout vias are already placed by `fanout.py` (now emitted explicitly by `FastRouteRunner.build_command()` when `fanout_enabled=False`; verified at `--max-time=45`: `LogicAnalyzer16` went from 0 auto-routing passes to `409 -> 160` unrouted / score `512.54`, `BgaRfBenchmark` improved from `84 -> 59` unrouted / score `665.71 -> 764.92`).
- [ ] **6-layer HDI routing convergence (`BgaRfBenchmark`, `LogicAnalyzer16`):** Currently `0/1` on both boards (`19/19` zero DRC violations, total unconnected `107 -> 2`, `-98.1%`). Remaining items to investigate (note: `LogicAnalyzer16` re-run is still pending after cancelling the stalled `BgaRfBenchmark` batch):
  - `BgaRfBenchmark` (`0/1`, `max_decoupling=7.45 mm`, `SMPS=3.08 nH`): single blocked row-2 ball `U2.B10` (`CLK_100M_FPGA -> R_CLK.2`) on `csfBGA285` (0.4 mm pitch) — inspect dog-bone escape via placement in `fanout.py`.
  - `LogicAnalyzer16` (`0/1`, `max_decoupling=4.62 mm`, `esd_offline=0`): single congested net `FIFO_D20` (`U1.93 -> U3.64`, `length=15.6 mm`) — check local escape margin / rip-up priority between `ECP5` and `FT601Q`.

### Tooling & Research
- [ ] **Evaluate Google Mantis:** Assess how Google Mantis can be used/integrated in the `prompt2gerber` workflow (e.g., automated analysis, agent tooling, or verification).

### Datasheets to Fetch Manually (32 / 103)

**Where to store them (outside git, user cache directory):**
- Windows: `C:\Users\<User>\AppData\Local\prompt2gerber\prompt2gerber\Cache\components\datasheets\<Cache Filename>`
- Linux/macOS: `<user_cache_dir("prompt2gerber")>/components/datasheets/<Cache Filename>`
- Naming rule: exact `<Cache Filename>` shown below (`_safe_filename(mpn) + ".pdf"` — special chars like `/`, `+`, `(`, `)` are replaced/stripped).
- After dropping a PDF, run `uv run prompt2gerber components extract --mpn <MPN>` and `uv run prompt2gerber components verify --mpn <MPN>` to compute `datasheet_sha256` and attach verbatim pin `cite`s.

| Component JSON | MPN | Cache Filename | Current URL |
|---|---|---|---|
| `analog/ad9226arsz.json` | `AD9226ARSZ` | `AD9226ARSZ.pdf` | https://www.analog.com/media/en/technical-documentation/data-sheets/AD9226.pdf |
| `audio-display/max7219cng.json` | `MAX7219CNG` | `MAX7219CNG.pdf` | https://www.analog.com/media/en/technical-documentation/data-sheets/MAX7219-MAX7221.pdf |
| `audio-display/pca9685.json` | `PCA9685` | `PCA9685.pdf` | https://www.nxp.com/products/interfaces/i2c-controllers-and-bridges/ic-bus-constant-current-led-controllers/16-channel-12-bit-pwm-fm-i2c-bus-led-controller:PCA9685 |
| `comms-interface/ch340g.json` | `CH340G` | `CH340G.pdf` | https://www.wch-ic.com/downloads/CH340DS1_PDF.html |
| `comms-interface/cp2102n-a02-gqfn28.json` | `CP2102N-A02-GQFN28` | `CP2102N-A02-GQFN28.pdf` | https://www.silabs.com/interface/usb-bridges/usbxpress-usb-bridges/device.cp2102n-gqfn28 |
| `comms-interface/ft232rl.json` | `FT232RL` | `FT232RL.pdf` | https://www.ftdichip.com/Support/Documents/DataSheets/ICs/DS_FT232R.pdf |
| `comms-interface/lan8720a.json` | `LAN8720A` | `LAN8720A.pdf` | https://www.microchip.com/en-us/product/LAN8720A |
| `comms-interface/max3232ese.json` | `MAX3232ESE+` | `MAX3232ESE.pdf` | https://www.analog.com/en/products/max3232.html |
| `comms-interface/max485esa.json` | `MAX485ESA+` | `MAX485ESA.pdf` | https://www.analog.com/media/en/technical-documentation/data-sheets/max481-max1487.pdf |
| `comms-interface/mcp2515-i-so.json` | `MCP2515-I/SO` | `MCP2515-I_SO.pdf` | https://www.microchip.com/en-us/product/MCP2515 |
| `comms-interface/w5500.json` | `W5500` | `W5500.pdf` | https://docs.wiznet.io/Product/iEthernet/W5500/datasheet |
| `comms-interface/xu208-256-tq64.json` | `XU208-256-TQ64` | `XU208-256-TQ64.pdf` | https://www.xmos.com/download/XU208-256-TQ64-Datasheet(1.16).pdf |
| `drivers-switches/2n7002.json` | `2N7002` | `2N7002.pdf` | https://assets.nexperia.com/documents/data-sheet/2N7002.pdf |
| `drivers-switches/irlz44n.json` | `IRLZ44N` | `IRLZ44N.pdf` | https://www.infineon.com/dgdl/Infineon-IRLZ44N-DataSheet-v01_01-EN.pdf?fileId=5546d462533600a40153567217c32725 |
| `mcu-wireless/lfe5u-12f-6mg285c.json` | `LFE5U-12F-6MG285C` | `LFE5U-12F-6MG285C.pdf` | https://www.latticesemi.com/view_document?literature_id=def014-05441584 |
| `mcu-wireless/rfm95w-868s2.json` | `RFM95W-868S2` | `RFM95W-868S2.pdf` | https://www.hoperf.com/data/upload/portal/20190801/RFM95W-V2.0.pdf |
| `memory-timing/as6c4008-55tin.json` | `AS6C4008-55TIN` | `AS6C4008-55TIN.pdf` | https://www.alliancememory.com/wp-content/uploads/pdf/sram/fa/as6c4008.pdf |
| `memory-timing/ds3231sn.json` | `DS3231SN` | `DS3231SN.pdf` | https://www.analog.com/media/en/technical-documentation/data-sheets/DS3231.pdf |
| `memory-timing/pcf8563t.json` | `PCF8563T` | `PCF8563T.pdf` | https://www.nxp.com/products/interfaces/i2c-controllers-and-bridges/real-time-clocks/real-time-clocks-rtcs/real-time-clock-calendar:PCF8563 |
| `memory-timing/w25q128jvs.json` | `W25Q128JVS` | `W25Q128JVS.pdf` | https://www.winbond.com/resource-files/w25q128jv%20spi%20revg%2008032018.pdf |
| `power/ams1117-3.3.json` | `AMS1117-3.3` | `AMS1117-3.3.pdf` | https://datasheet.lcsc.com/lcsc/1811131831_Advanced-Monolithic-Systems-AMS1117-3.3_C6186.pdf |
| `power/ams1117-5.0.json` | `AMS1117-5.0` | `AMS1117-5.0.pdf` | https://www.advanced-monolithic.com/pdf/ds1117.pdf |
| `power/mcp1702-3302e-to.json` | `MCP1702-3302E/TO` | `MCP1702-3302E_TO.pdf` | https://www.microchip.com/en-us/product/MCP1702 |
| `power/mp1584en.json` | `MP1584EN` | `MP1584EN.pdf` | https://www.monolithicpower.com/en/mp1584.html |
| `power/tp4056.json` | `TP4056` | `TP4056.pdf` | https://www.rlocman.ru/datasheet/img.php?di=169473 |
| `power/xc6206p332mr.json` | `XC6206P332MR` | `XC6206P332MR.pdf` | https://www.torex-europe.com/products/group-list/xc6206/ |
| `sensors/bh1750fvi.json` | `BH1750FVI` | `BH1750FVI.pdf` | https://www.mouser.com/datasheet/2/348/bh1750fvi-e-186247.pdf |
| `sensors/bmp280.json` | `BMP280` | `BMP280.pdf` | https://ae-bst.resource.bosch.com/media/_tech/media/datasheets/BST-BMP280-DS001-19.pdf |
| `sensors/htu21d-f.json` | `HTU21D(F)` | `HTU21D_F.pdf` | https://www.te.com/en/product-HPP845E131R4.html |
| `sensors/icm-20948.json` | `ICM-20948` | `ICM-20948.pdf` | https://invensense.tdk.com/wp-content/uploads/2024/03/DS-000189-ICM-20948-v1.6.pdf |
| `sensors/sht31-dis-b.json` | `SHT31-DIS-B` | `SHT31-DIS-B.pdf` | https://www.sensirion.com/media/documents/C365C8EA/65C59F7C/Datasheet_SHT3x_DIS.pdf |
| `sensors/sht40-ad1b-r2.json` | `SHT40-AD1B-R2` | `SHT40-AD1B-R2.pdf` | https://sensirion.com/media/documents/33FD6951/662A593A/HT_DS_Datasheet_SHT4x.pdf |
