# Component Database Catalog

Generated automatically from `catalog.json` and `data/components/<family>/*.json`.

**Total:** `527` components — **Verified:** `29` · **IA Extracted:** `74` · **To Do:** `424`

| Family | Verified | IA Extracted | To Do | Total |
| :--- | :---: | :---: | :---: | :---: |
| [Microcontrollers, SoCs and wireless modules](#mcu-wireless) (`mcu-wireless/`) | 8 | 11 | 37 | 56 |
| [Power management, regulators and battery charging](#power) (`power/`) | 8 | 11 | 35 | 54 |
| [Analog amplifiers, comparators, ADCs and DACs](#analog) (`analog/`) | 1 | 6 | 45 | 52 |
| [Digital logic, buffers, counters and interface logic](#logic) (`logic/`) | 0 | 5 | 46 | 51 |
| [Transistors, MOSFETs, motor drivers and power switches](#drivers-switches) (`drivers-switches/`) | 1 | 10 | 42 | 53 |
| [Wired and wireless communication, USB, CAN and serial](#comms-interface) (`comms-interface/`) | 4 | 10 | 40 | 54 |
| [Sensors and sensor interfaces](#sensors) (`sensors/`) | 1 | 10 | 39 | 50 |
| [Memory, clocks, timing and real-time clock ICs](#memory-timing) (`memory-timing/`) | 3 | 4 | 46 | 53 |
| [Diodes, protection, isolation and optocouplers](#protection-isolation) (`protection-isolation/`) | 1 | 4 | 47 | 52 |
| [Displays, LED drivers, audio and user-interface ICs](#audio-display) (`audio-display/`) | 2 | 2 | 47 | 51 |

## Microcontrollers, SoCs and wireless modules (`mcu-wireless`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `ESP32-D0WD-V3` | Espressif | To Do | — |
| `ESP32-D0WDQ6` | Espressif | To Do | — |
| `ESP32-S2` | Espressif | IA Extracted | `Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP4x4mm_ThermalVias` |
| `ESP32-S3` | Espressif | IA Extracted | `Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP4x4mm_ThermalVias` |
| `ESP32-C3` | Espressif | IA Extracted | `Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.7x3.7mm_ThermalVias` |
| `ESP32-C6` | Espressif | IA Extracted | `Package_DFN_QFN:VQFN-40-1EP_5x5mm_P0.4mm_EP3.3x3.3mm_ThermalVias` |
| `ESP32-H2` | Espressif | To Do | — |
| `ESP8266EX` | Espressif | To Do | — |
| `ESP32-WROOM-32E` | Espressif | IA Extracted | `RF_Module:ESP32-WROOM-32E` |
| `ESP32-WROOM-32UE` | Espressif | To Do | — |
| `ESP32-S3-WROOM-1` | Espressif | Verified | `RF_Module:ESP32-S3-WROOM-1` |
| `ESP32-S3-WROOM-1U` | Espressif | To Do | — |
| `ESP32-C3-WROOM-02` | Espressif | To Do | — |
| `ESP32-C6-WROOM-1` | Espressif | To Do | — |
| `ESP32-PICO-D4` | Espressif | To Do | — |
| `ESP32-S3-MINI-1` | Espressif | IA Extracted | `RF_Module:ESP32-S3-MINI-1` |
| `ESP32-C3-MINI-1` | Espressif | IA Extracted | `RF_Module:ESP32-C3-MINI-1` |
| `ESP32-S2-MINI-1` | Espressif | To Do | — |
| `STM32F103C8T6` | STMicroelectronics | IA Extracted | `Package_QFP:LQFP-48_7x7mm_P0.5mm` |
| `STM32F103CBT6` | STMicroelectronics | To Do | — |
| `STM32F030F4P6` | STMicroelectronics | To Do | — |
| `STM32F072C8T6` | STMicroelectronics | To Do | — |
| `STM32F401CCU6` | STMicroelectronics | IA Extracted | `Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm_ThermalVias` |
| `STM32F411CEU6` | STMicroelectronics | To Do | — |
| `STM32F405RGT6` | STMicroelectronics | To Do | — |
| `STM32F407VGT6` | STMicroelectronics | To Do | — |
| `STM32G030F6P6` | STMicroelectronics | To Do | — |
| `STM32G031K8T6` | STMicroelectronics | To Do | — |
| `STM32G071RBT6` | STMicroelectronics | To Do | — |
| `STM32G0B1CET6` | STMicroelectronics | To Do | — |
| `STM32G431CBU6` | STMicroelectronics | To Do | — |
| `STM32G474RET6` | STMicroelectronics | To Do | — |
| `STM32L031K6T6` | STMicroelectronics | To Do | — |
| `STM32L072CZ` | STMicroelectronics | To Do | — |
| `STM32L476RGT6` | STMicroelectronics | To Do | — |
| `STM32H743VIT6` | STMicroelectronics | To Do | — |
| `STM32H750VBT6` | STMicroelectronics | To Do | — |
| `ATmega328P-AU` | Microchip | IA Extracted | `Package_QFP:TQFP-32_7x7mm_P0.8mm` |
| `ATmega328P-PU` | Microchip | To Do | — |
| `ATmega2560-16AU` | Microchip | To Do | — |
| `ATtiny85-20PU` | Microchip | IA Extracted | `Package_DIP:DIP-8_W7.62mm` |
| `ATtiny1616-MNR` | Microchip | To Do | — |
| `ATmega4809-MU` | Microchip | To Do | — |
| `PIC16F877A-I/P` | Microchip | To Do | — |
| `PIC16F18346-I/SS` | Microchip | To Do | — |
| `PIC18F4550-I/P` | Microchip | To Do | — |
| `PIC18F25K22-I/SP` | Microchip | To Do | — |
| `RP2040` | Raspberry Pi | Verified | `Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm` |
| `RP2350A` | Raspberry Pi | To Do | — |
| `ATSAMD21G18A-AU` | Microchip | To Do | — |
| `LFE5U-12F-6MG285C` | Lattice Semiconductor | Verified | `Custom_MixedSignal:csfBGA285_10x10mm_P0.5mm` |
| `LFE5U-25F-6TN144C` | Lattice Semiconductor | Verified | `Package_QFP:TQFP-144_20x20mm_P0.5mm` |
| `RFM95W-868S2` | HopeRF | Verified | `RF_Module:HOPERF_RFM9XW_SMD` |
| `STM32L071KBT6` | STMicroelectronics | Verified | `Package_QFP:LQFP-32_7x7mm_P0.8mm` |
| `W65C02S6TQG-14` | Western Design Center | Verified | `Package_QFP:LQFP-44_10x10mm_P0.8mm` |
| `SN74LVC1T45DBVR` | Texas Instruments | Verified | `Package_TO_SOT_SMD:SOT-23-6` |

## Power management, regulators and battery charging (`power`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `LM7805CT` | STMicroelectronics | IA Extracted | `Package_TO_SOT_THT:TO-220-3_Vertical` |
| `LM7809CT` | STMicroelectronics | To Do | — |
| `LM7812CT` | STMicroelectronics | To Do | — |
| `LM7905CT` | STMicroelectronics | To Do | — |
| `LM317T` | STMicroelectronics | IA Extracted | `Package_TO_SOT_THT:TO-220-3_Vertical` |
| `LM337T` | STMicroelectronics | To Do | — |
| `L7805CV` | STMicroelectronics | To Do | — |
| `LD1117S33TR` | STMicroelectronics | IA Extracted | `Package_TO_SOT_SMD:SOT-223-3_TabPin2` |
| `LD1117S50TR` | STMicroelectronics | To Do | — |
| `AMS1117-3.3` | Advanced Monolithic Systems | Verified | `Package_TO_SOT_SMD:SOT-223-3_TabPin2` |
| `AMS1117-5.0` | Advanced Monolithic Systems | Verified | `Package_TO_SOT_SMD:SOT-223-3_TabPin2` |
| `LM1117MPX-3.3` | Texas Instruments | IA Extracted | `Package_TO_SOT_SMD:SOT-223-3_TabPin2` |
| `MCP1700-3302E/TT` | Microchip | To Do | — |
| `MCP1702-3302E/TO` | Microchip | IA Extracted | `Package_TO_SOT_THT:TO-92_Inline` |
| `MCP1825S-3302E/DB` | Microchip | To Do | — |
| `MIC5504-3.3YM5` | Microchip | IA Extracted | `Package_TO_SOT_SMD:SOT-23-5` |
| `MIC5219-3.3YM5` | Microchip | To Do | — |
| `AP2112K-3.3TRG1` | Diodes Incorporated | Verified | `Package_TO_SOT_SMD:SOT-23-5` |
| `XC6206P332MR` | Torex | IA Extracted | `Package_TO_SOT_SMD:SOT-23` |
| `RT9013-33GB` | Richtek | To Do | — |
| `TPS7A0233PDBVR` | Texas Instruments | To Do | — |
| `TPS7A2033PDBVR` | Texas Instruments | IA Extracted | `Package_TO_SOT_SMD:SOT-23-5` |
| `TPS7A0533PDBVR` | Texas Instruments | To Do | — |
| `TPS62160DSGR` | Texas Instruments | To Do | — |
| `TPS62162DSGR` | Texas Instruments | To Do | — |
| `TPS62130RGTR` | Texas Instruments | To Do | — |
| `TPS5430DDAR` | Texas Instruments | To Do | — |
| `TPS54331DR` | Texas Instruments | Verified | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `TPS562200DDCR` | Texas Instruments | To Do | — |
| `TPS563200DDCR` | Texas Instruments | To Do | — |
| `LM2596S-ADJ` | Texas Instruments | To Do | — |
| `LM2596S-5.0` | Texas Instruments | IA Extracted | `Package_TO_SOT_SMD:TO-263-5_TabPin3` |
| `LM2576T-5.0` | Texas Instruments | To Do | — |
| `MP1584EN` | Monolithic Power Systems | IA Extracted | `Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.41x3.3mm` |
| `MP2307DN` | Monolithic Power Systems | To Do | — |
| `MP2315GJ` | Monolithic Power Systems | To Do | — |
| `XL4015E1` | XLSEMI | To Do | — |
| `MT3608` | Aerosemi | To Do | — |
| `LT8608S` | Analog Devices | To Do | — |
| `LT1763CS8-3.3` | Analog Devices | To Do | — |
| `MCP73831T-2ACI/OT` | Microchip | To Do | — |
| `BQ24074RGTR` | Texas Instruments | To Do | — |
| `BQ25895RTWR` | Texas Instruments | To Do | — |
| `BQ24195LRTWR` | Texas Instruments | To Do | — |
| `TP4056` | NanJing Top Power | IA Extracted | `Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.41x3.3mm` |
| `MAX17048G+T10` | Analog Devices | To Do | — |
| `DW01A` | Fortune Semiconductor | To Do | — |
| `FS8205A` | Fortune Semiconductor | To Do | — |
| `BQ24650RVAR` | Texas Instruments | To Do | — |
| `MAX1811ESA+` | Analog Devices | To Do | — |
| `AP2112K-2.5` | Diodes Incorporated | Verified | `Package_TO_SOT_SMD:SOT-23-5` |
| `LDL1117S33R` | STMicroelectronics | Verified | `Package_TO_SOT_SMD:SOT-223-3_TabPin2` |
| `MCP1700T-3302E/TT` | Microchip Technology | Verified | `Package_TO_SOT_SMD:SOT-23` |
| `TLV62569DBVR` | Texas Instruments | Verified | `Package_TO_SOT_SMD:SOT-23-5` |

## Analog amplifiers, comparators, ADCs and DACs (`analog`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `LM358N` | Texas Instruments | To Do | — |
| `LM358DR` | Texas Instruments | IA Extracted | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `LM324N` | Texas Instruments | To Do | — |
| `LM324DR` | Texas Instruments | IA Extracted | `Package_SO:SOIC-14_3.9x8.7mm_P1.27mm` |
| `LM2904N` | Texas Instruments | To Do | — |
| `TL072CP` | Texas Instruments | IA Extracted | `Package_DIP:DIP-8_W7.62mm` |
| `TL074CN` | Texas Instruments | To Do | — |
| `NE5532P` | Texas Instruments | IA Extracted | `Package_DIP:DIP-8_W7.62mm` |
| `OPA2134PA` | Texas Instruments | To Do | — |
| `OPA197ID` | Texas Instruments | To Do | — |
| `OPA333AIDBVR` | Texas Instruments | To Do | — |
| `OPA320AIDBVR` | Texas Instruments | To Do | — |
| `MCP6002-I/P` | Microchip | To Do | — |
| `MCP6004-I/SL` | Microchip | To Do | — |
| `MCP6022-I/SN` | Microchip | To Do | — |
| `MCP604-I/P` | Microchip | To Do | — |
| `LMV358IDR` | Texas Instruments | To Do | — |
| `TSV912IDT` | STMicroelectronics | To Do | — |
| `AD8606ARZ` | Analog Devices | To Do | — |
| `AD823ARZ` | Analog Devices | To Do | — |
| `LM393P` | Texas Instruments | To Do | — |
| `LM393DR` | Texas Instruments | To Do | — |
| `LM339N` | Texas Instruments | To Do | — |
| `LMV331IDBVR` | Texas Instruments | To Do | — |
| `TLV3702IDR` | Texas Instruments | To Do | — |
| `MCP6542-I/SN` | Microchip | To Do | — |
| `MCP6561T-E/OT` | Microchip | To Do | — |
| `TLV1702AIDR` | Texas Instruments | To Do | — |
| `INA219AIDCNR` | Texas Instruments | IA Extracted | `Package_TO_SOT_SMD:SOT-23-8` |
| `INA226AIDGSR` | Texas Instruments | To Do | — |
| `INA180A1IDBVR` | Texas Instruments | To Do | — |
| `INA181A2IDBVR` | Texas Instruments | To Do | — |
| `INA333AIDGKR` | Texas Instruments | To Do | — |
| `AD623ARZ` | Analog Devices | To Do | — |
| `MCP4725A0T-E/CH` | Microchip | To Do | — |
| `MCP4728-E/UN` | Microchip | To Do | — |
| `DAC8562IAPW` | Texas Instruments | To Do | — |
| `MCP4921-E/P` | Microchip | To Do | — |
| `ADS1115IDGSR` | Texas Instruments | To Do | — |
| `ADS1015IDGSR` | Texas Instruments | To Do | — |
| `ADS1256IDBR` | Texas Instruments | To Do | — |
| `ADS1220IPWR` | Texas Instruments | To Do | — |
| `MCP3008-I/P` | Microchip | To Do | — |
| `MCP3202-CI/P` | Microchip | To Do | — |
| `MCP3208-CI/SL` | Microchip | To Do | — |
| `AD9833BRMZ` | Analog Devices | To Do | — |
| `AD9850BRSZ` | Analog Devices | To Do | — |
| `TLV9062IDR` | Texas Instruments | To Do | — |
| `OPA1678IDR` | Texas Instruments | To Do | — |
| `MCP6001T-I/OT` | Microchip | To Do | — |
| `AD9226ARSZ` | Analog Devices | Verified | `Package_SO:SSOP-28_5.3x10.2mm_P0.65mm` |
| `ADS1115IDGST` | Texas Instruments | IA Extracted | `Package_SO:MSOP-10_3x3mm_P0.5mm` |

## Digital logic, buffers, counters and interface logic (`logic`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `SN74HC00N` | Texas Instruments | To Do | — |
| `SN74HC02N` | Texas Instruments | To Do | — |
| `SN74HC04N` | Texas Instruments | IA Extracted | `Package_DIP:DIP-14_W7.62mm` |
| `SN74HC08N` | Texas Instruments | To Do | — |
| `SN74HC14N` | Texas Instruments | IA Extracted | `Package_DIP:DIP-14_W7.62mm` |
| `SN74HC20N` | Texas Instruments | To Do | — |
| `SN74HC32N` | Texas Instruments | To Do | — |
| `SN74HC74N` | Texas Instruments | To Do | — |
| `SN74HC86N` | Texas Instruments | To Do | — |
| `SN74HC125N` | Texas Instruments | IA Extracted | `Package_DIP:DIP-14_W7.62mm` |
| `SN74HC138N` | Texas Instruments | To Do | — |
| `SN74HC139N` | Texas Instruments | To Do | — |
| `SN74HC154N` | Texas Instruments | To Do | — |
| `SN74HC157N` | Texas Instruments | To Do | — |
| `SN74HC165N` | Texas Instruments | To Do | — |
| `SN74HC166N` | Texas Instruments | To Do | — |
| `SN74HC173N` | Texas Instruments | To Do | — |
| `SN74HC174N` | Texas Instruments | To Do | — |
| `SN74HC193N` | Texas Instruments | To Do | — |
| `SN74HC244N` | Texas Instruments | To Do | — |
| `SN74HC245N` | Texas Instruments | To Do | — |
| `SN74HC273N` | Texas Instruments | To Do | — |
| `SN74HC595N` | Texas Instruments | IA Extracted | `Package_DIP:DIP-16_W7.62mm` |
| `SN74HC597N` | Texas Instruments | To Do | — |
| `SN74HC688N` | Texas Instruments | To Do | — |
| `SN74HCT14N` | Texas Instruments | To Do | — |
| `SN74HCT125N` | Texas Instruments | To Do | — |
| `SN74HCT245N` | Texas Instruments | To Do | — |
| `SN74LVC1G04DBVR` | Texas Instruments | To Do | — |
| `SN74LVC1G08DBVR` | Texas Instruments | To Do | — |
| `SN74LVC1G14DBVR` | Texas Instruments | To Do | — |
| `SN74LVC1G17DBVR` | Texas Instruments | To Do | — |
| `SN74LVC1G32DBVR` | Texas Instruments | To Do | — |
| `SN74LVC2T45DCTR` | Texas Instruments | To Do | — |
| `SN74LVC245APW` | Texas Instruments | To Do | — |
| `SN74AHCT125N` | Texas Instruments | To Do | — |
| `SN74AHC595N` | Texas Instruments | To Do | — |
| `CD4011BE` | Texas Instruments | To Do | — |
| `CD4013BE` | Texas Instruments | To Do | — |
| `CD4017BE` | Texas Instruments | To Do | — |
| `CD4020BE` | Texas Instruments | To Do | — |
| `CD4040BE` | Texas Instruments | To Do | — |
| `CD4051BE` | Texas Instruments | To Do | — |
| `CD4052BE` | Texas Instruments | To Do | — |
| `CD4060BE` | Texas Instruments | To Do | — |
| `CD4066BE` | Texas Instruments | To Do | — |
| `CD4093BE` | Texas Instruments | To Do | — |
| `CD4511BE` | Texas Instruments | To Do | — |
| `CD4538BE` | Texas Instruments | To Do | — |
| `74HC4067` | Nexperia | To Do | — |
| `CD74HC4067SM` | Texas Instruments | IA Extracted | `Package_SO:SSOP-24_5.3x8.2mm_P0.65mm` |

## Transistors, MOSFETs, motor drivers and power switches (`drivers-switches`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `2N2222A` | onsemi | IA Extracted | `Package_TO_SOT_THT:TO-92_Inline` |
| `PN2222A` | onsemi | To Do | — |
| `BC547B` | Nexperia | To Do | — |
| `BC548B` | Nexperia | To Do | — |
| `BC557B` | Nexperia | To Do | — |
| `BC558B` | Nexperia | To Do | — |
| `2N3904` | onsemi | IA Extracted | `Package_TO_SOT_THT:TO-92_Inline` |
| `2N3906` | onsemi | IA Extracted | `Package_TO_SOT_THT:TO-92_Inline` |
| `2N7000` | onsemi | To Do | — |
| `2N7002` | Nexperia | IA Extracted | `Package_TO_SOT_SMD:SOT-23` |
| `BSS138` | Nexperia | To Do | — |
| `BS170` | onsemi | To Do | — |
| `BS250` | onsemi | To Do | — |
| `AO3400A` | Alpha & Omega Semiconductor | IA Extracted | `Package_TO_SOT_SMD:SOT-23` |
| `AO3401A` | Alpha & Omega Semiconductor | IA Extracted | `Package_TO_SOT_SMD:SOT-23` |
| `AO3407A` | Alpha & Omega Semiconductor | To Do | — |
| `IRLZ44N` | Infineon | IA Extracted | `Package_TO_SOT_THT:TO-220-3_Vertical` |
| `IRLZ34N` | Infineon | To Do | — |
| `IRFZ44N` | Infineon | To Do | — |
| `IRF3205` | Infineon | To Do | — |
| `IRLML2502` | Infineon | To Do | — |
| `IRLML6344` | Infineon | To Do | — |
| `IRF540N` | Infineon | To Do | — |
| `IRF9540N` | Infineon | To Do | — |
| `FQP30N06L` | onsemi | To Do | — |
| `FQP27P06` | onsemi | To Do | — |
| `STP55NF06` | STMicroelectronics | To Do | — |
| `STP16NF06` | STMicroelectronics | To Do | — |
| `STP75NF75` | STMicroelectronics | To Do | — |
| `CSD18540Q5B` | Texas Instruments | To Do | — |
| `CSD17577Q5A` | Texas Instruments | To Do | — |
| `SI2302` | Vishay | To Do | — |
| `SI2301` | Vishay | To Do | — |
| `DMG3402L` | Diodes Incorporated | To Do | — |
| `DMG2305UX` | Diodes Incorporated | To Do | — |
| `DMP3010LSS` | Diodes Incorporated | To Do | — |
| `ULN2003A` | Texas Instruments | To Do | — |
| `ULN2803A` | Texas Instruments | To Do | — |
| `L293DNE` | Texas Instruments | To Do | — |
| `L298N` | STMicroelectronics | IA Extracted | `Package_TO_SOT_THT:TO-220-15_P2.54x5.08mm_StaggerOdd_Lead4.58mm_Vertical` |
| `DRV8833PWP` | Texas Instruments | To Do | — |
| `DRV8825PWP` | Texas Instruments | To Do | — |
| `A4988SETTR-T` | Allegro MicroSystems | To Do | — |
| `TB6612FNG` | Toshiba | To Do | — |
| `TMC2209-LA` | Analog Devices / Trinamic | To Do | — |
| `TMC2130-LA` | Analog Devices / Trinamic | To Do | — |
| `PCA9685PW` | NXP Semiconductors | To Do | — |
| `BTS7960B` | Infineon | To Do | — |
| `IR2104S` | Infineon | To Do | — |
| `IR2110S` | Infineon | To Do | — |
| `DRV8871DDA` | Texas Instruments | Verified | `Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.95x4.9mm_Mask2.71x3.4mm` |
| `DRV8833PWPR` | Texas Instruments | IA Extracted | `Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm_Mask2.46x2.31mm_ThermalVias` |
| `ULN2003ADR` | Texas Instruments | IA Extracted | `Package_SO:SOIC-16_3.9x9.9mm_P1.27mm` |

## Wired and wireless communication, USB, CAN and serial (`comms-interface`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `MAX232CPE` | Texas Instruments | IA Extracted | `Package_DIP:DIP-16_W7.62mm` |
| `MAX3232ESE+` | Analog Devices | IA Extracted | `Package_SO:SOIC-16_3.9x9.9mm_P1.27mm` |
| `SP3232EEN-L/TR` | MaxLinear | To Do | — |
| `MAX485ESA+` | Analog Devices | IA Extracted | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `MAX3485ESA+` | Analog Devices | To Do | — |
| `SN65HVD230DR` | Texas Instruments | IA Extracted | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `SN65HVD232DR` | Texas Instruments | To Do | — |
| `SN65HVD1050DR` | Texas Instruments | To Do | — |
| `MCP2551-I/P` | Microchip | To Do | — |
| `MCP2562-E/SN` | Microchip | To Do | — |
| `MCP2515-I/SO` | Microchip | IA Extracted | `Package_SO:SOIC-18W_7.5x11.6mm_P1.27mm` |
| `MCP2517FD-H/SO` | Microchip | To Do | — |
| `TJA1050T/CM` | NXP Semiconductors | To Do | — |
| `TJA1051T/3` | NXP Semiconductors | To Do | — |
| `TJA1042T/3` | NXP Semiconductors | To Do | — |
| `PCA82C251T/YM` | NXP Semiconductors | To Do | — |
| `ISO1050DUB` | Texas Instruments | To Do | — |
| `ADM485ARZ` | Analog Devices | To Do | — |
| `ADM2483BRWZ` | Analog Devices | To Do | — |
| `CH340C` | WCH | To Do | — |
| `CH340G` | WCH | IA Extracted | `Package_SO:SOIC-16_3.9x9.9mm_P1.27mm` |
| `CH341A` | WCH | To Do | — |
| `CP2102N-A02-GQFN28` | Silicon Labs | IA Extracted | `Package_DFN_QFN:QFN-28-1EP_5x5mm_P0.5mm_EP3.35x3.35mm` |
| `CP2104-F03-GMR` | Silicon Labs | To Do | — |
| `FT232RL` | FTDI | IA Extracted | `Package_SO:SSOP-28_5.3x10.2mm_P0.65mm` |
| `FT231XQ-R` | FTDI | To Do | — |
| `FT2232HL` | FTDI | To Do | — |
| `MCP2221A-I/SL` | Microchip | To Do | — |
| `USB2514B-AEZC` | Microchip | To Do | — |
| `USBLC6-2SC6` | STMicroelectronics | Verified | `Package_TO_SOT_SMD:SOT-23-6` |
| `USB3300-EZK` | Microchip | To Do | — |
| `LAN8720A-CP` | Microchip | To Do | — |
| `W5500` | WIZnet | IA Extracted | `Package_QFP:LQFP-48_7x7mm_P0.5mm` |
| `ENC28J60-I/SP` | Microchip | To Do | — |
| `KSZ8081RNAIA` | Microchip | To Do | — |
| `DP83848C` | Texas Instruments | To Do | — |
| `DP83825I` | Texas Instruments | To Do | — |
| `SX1276IMLTRT` | Semtech | To Do | — |
| `SX1262IMLTRT` | Semtech | To Do | — |
| `CC1101RGPR` | Texas Instruments | To Do | — |
| `nRF24L01+` | Nordic Semiconductor | To Do | — |
| `MCP2200-I/SO` | Microchip | To Do | — |
| `ISO7721DR` | Texas Instruments | To Do | — |
| `ADuM1201ARZ` | Analog Devices | To Do | — |
| `ADuM3160BRWZ` | Analog Devices | To Do | — |
| `TUSB2046BIRHBR` | Texas Instruments | To Do | — |
| `USB2512B-AEZC` | Microchip | To Do | — |
| `KSZ8863RLLI` | Microchip | To Do | — |
| `ENC424J600-I/PT` | Microchip | To Do | — |
| `MAX13487EESA+` | Analog Devices | To Do | — |
| `E-L9637D013TR` | STMicroelectronics | Verified | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `TJA1051T/3/1J` | NXP Semiconductors | Verified | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `XU208-256-TQ64` | XMOS | Verified | `Package_QFP:TQFP-64-1EP_10x10mm_P0.5mm_EP5.305x5.305mm` |
| `LAN8720A` | Microchip | IA Extracted | `Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.5x2.5mm` |

## Sensors and sensor interfaces (`sensors`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `BME280` | Bosch Sensortec | IA Extracted | `Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering` |
| `BMP280` | Bosch Sensortec | IA Extracted | `Package_LGA:Bosch_LGA-8_2x2.5mm_P0.65mm_ClockwisePinNumbering` |
| `BMP388` | Bosch Sensortec | IA Extracted | `Package_LGA:Bosch_LGA-10_2x2mm_P0.5mm` |
| `BME680` | Bosch Sensortec | IA Extracted | `Package_LGA:Bosch_LGA-8_3x3mm_P0.8mm_ClockwisePinNumbering` |
| `BME688` | Bosch Sensortec | To Do | — |
| `BMP180` | Bosch Sensortec | To Do | — |
| `SHT30-DIS-B` | Sensirion | To Do | — |
| `SHT31-DIS-B` | Sensirion | IA Extracted | `Sensor_Humidity:Sensirion_DFN-8-1EP_2.5x2.5mm_P0.5mm_EP1.1x1.7mm` |
| `SHT35-DIS-B` | Sensirion | To Do | — |
| `SHT40-AD1B-R2` | Sensirion | Verified | `Sensor_Humidity:Sensirion_DFN-4_1.5x1.5mm_P0.8mm_SHT4x_NoCentralPad` |
| `HTU21D(F)` | TE Connectivity | IA Extracted | `Package_DFN_QFN:DFN-6-1EP_3x3mm_P1mm_EP1.5x2.4mm` |
| `HDC1080DMBR` | Texas Instruments | To Do | — |
| `AHT20` | Aosong | To Do | — |
| `DHT11` | Aosong | To Do | — |
| `DHT22 / AM2302` | Aosong | To Do | — |
| `DS18B20+` | Analog Devices | To Do | — |
| `DS18B20-PAR+` | Analog Devices | To Do | — |
| `TMP102AIDRLR` | Texas Instruments | To Do | — |
| `TMP117AIDRVR` | Texas Instruments | To Do | — |
| `LM75BIMX-3` | NXP Semiconductors | To Do | — |
| `MCP9808T-E/MC` | Microchip | To Do | — |
| `MAX31820` | Analog Devices | To Do | — |
| `MAX6675ISA+` | Analog Devices | To Do | — |
| `MAX31855KASA+` | Analog Devices | To Do | — |
| `MAX31865ATP+` | Analog Devices | To Do | — |
| `MPU-6050` | TDK InvenSense | IA Extracted | `Sensor_Motion:InvenSense_QFN-24_4x4mm_P0.5mm` |
| `MPU-6500` | TDK InvenSense | To Do | — |
| `ICM-20948` | TDK InvenSense | IA Extracted | `Sensor_Motion:InvenSense_QFN-24_3x3mm_P0.4mm` |
| `ICM-42688-P` | TDK InvenSense | To Do | — |
| `LSM6DS3` | STMicroelectronics | To Do | — |
| `LSM6DSOX` | STMicroelectronics | To Do | — |
| `LIS3DH` | STMicroelectronics | To Do | — |
| `LIS2DH12` | STMicroelectronics | To Do | — |
| `LIS3MDL` | STMicroelectronics | To Do | — |
| `BNO055` | Bosch Sensortec | To Do | — |
| `BNO085` | CEVA | To Do | — |
| `ADXL345` | Analog Devices | To Do | — |
| `ADXL355` | Analog Devices | To Do | — |
| `HMC5883L` | Honeywell | To Do | — |
| `QMC5883L` | QST | To Do | — |
| `VL53L0X` | STMicroelectronics | IA Extracted | `OptoDevice:ST_VL53L0X` |
| `VL53L1X` | STMicroelectronics | To Do | — |
| `VL53L5CX` | STMicroelectronics | To Do | — |
| `HC-SR04` | Generic module | To Do | — |
| `TCS34725` | ams OSRAM | To Do | — |
| `BH1750FVI` | ROHM | IA Extracted | `Package_SON:ROHM_WSOF6_1.6x3.0mm_P0.5mm` |
| `TSL2561` | ams OSRAM | To Do | — |
| `VEML7700` | Vishay | To Do | — |
| `PIR AM312 module` | Generic module | To Do | — |
| `RCWL-0516 module` | Generic module | To Do | — |

## Memory, clocks, timing and real-time clock ICs (`memory-timing`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `24LC01B` | Microchip | To Do | — |
| `24LC02B` | Microchip | To Do | — |
| `24LC04B` | Microchip | To Do | — |
| `24LC08B` | Microchip | To Do | — |
| `24LC16B` | Microchip | To Do | — |
| `24LC32A` | Microchip | To Do | — |
| `24LC64` | Microchip | To Do | — |
| `24LC128` | Microchip | To Do | — |
| `24LC256` | Microchip | IA Extracted | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `24LC512` | Microchip | To Do | — |
| `AT24C02` | Microchip | To Do | — |
| `AT24C04` | Microchip | To Do | — |
| `AT24C32` | Microchip | To Do | — |
| `AT24C64` | Microchip | To Do | — |
| `AT24C256` | Microchip | IA Extracted | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `M24C02` | STMicroelectronics | To Do | — |
| `M24C64` | STMicroelectronics | To Do | — |
| `93LC46B` | Microchip | To Do | — |
| `93LC56B` | Microchip | To Do | — |
| `25LC256` | Microchip | To Do | — |
| `25AA1024` | Microchip | To Do | — |
| `W25Q16JV` | Winbond | To Do | — |
| `W25Q32JV` | Winbond | To Do | — |
| `W25Q64JV` | Winbond | To Do | — |
| `W25Q128JV` | Winbond | To Do | — |
| `W25Q256JV` | Winbond | To Do | — |
| `SST25VF016B` | Microchip | To Do | — |
| `SST26VF032B` | Microchip | To Do | — |
| `AT25SF041` | Adesto | To Do | — |
| `FM24CL64B` | Infineon | To Do | — |
| `CY15B104Q` | Infineon | To Do | — |
| `DS1307+` | Analog Devices | To Do | — |
| `DS3231SN` | Analog Devices | IA Extracted | `Package_SO:SOIC-16W_7.5x10.3mm_P1.27mm` |
| `PCF8523T` | NXP Semiconductors | To Do | — |
| `PCF8563T` | NXP Semiconductors | IA Extracted | `Package_SO:SOIC-8_3.9x4.9mm_P1.27mm` |
| `MCP7940N` | Microchip | To Do | — |
| `RV-3028-C7` | Micro Crystal | To Do | — |
| `DS3232SN` | Analog Devices | To Do | — |
| `DS1302` | Analog Devices | To Do | — |
| `DS1307 module` | Generic module | To Do | — |
| `DS3231 module` | Generic module | To Do | — |
| `NE555P` | Texas Instruments | To Do | — |
| `TLC555CP` | Texas Instruments | To Do | — |
| `LMC555CM` | Texas Instruments | To Do | — |
| `CD4047BE` | Texas Instruments | To Do | — |
| `DS18B20 timing interface` | Analog Devices | To Do | — |
| `Si5351A-B-GT` | Skyworks | To Do | — |
| `DSC1001DI5` | Microchip | To Do | — |
| `DSC6001CI2` | Microchip | To Do | — |
| `PCF2129T` | NXP Semiconductors | To Do | — |
| `AS6C4008-55TIN` | Alliance Memory | Verified | `Package_SO:TSOP-I-32_18.4x8mm_P0.5mm` |
| `W25Q128JVS` | Winbond | Verified | `Package_SO:SOIC-8_5.3x5.3mm_P1.27mm` |
| `W25Q32JVSS` | Winbond | Verified | `Package_SO:SOIC-8_5.3x5.3mm_P1.27mm` |

## Diodes, protection, isolation and optocouplers (`protection-isolation`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `1N4148` | Nexperia | IA Extracted | `Diode_THT:D_DO-35_SOD27_P7.62mm_Horizontal` |
| `1N914` | onsemi | To Do | — |
| `1N4001` | Vishay | To Do | — |
| `1N4004` | Vishay | To Do | — |
| `1N4007` | Vishay | To Do | — |
| `1N5817` | Vishay | To Do | — |
| `1N5819` | Vishay | IA Extracted | `Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal` |
| `SS14` | Diodes Incorporated | To Do | — |
| `SS24` | Diodes Incorporated | To Do | — |
| `SS34` | Diodes Incorporated | IA Extracted | `Diode_SMD:D_SMC` |
| `SS54` | Diodes Incorporated | To Do | — |
| `BAV99` | Nexperia | To Do | — |
| `BAT54` | Nexperia | To Do | — |
| `BAT54S` | Nexperia | To Do | — |
| `BAS16` | Nexperia | To Do | — |
| `UF4007` | Vishay | To Do | — |
| `FR107` | Vishay | To Do | — |
| `M7` | Diodes Incorporated | To Do | — |
| `SMBJ5.0A` | Littelfuse | To Do | — |
| `SMBJ12A` | Littelfuse | To Do | — |
| `SMBJ24A` | Littelfuse | To Do | — |
| `SMBJ33A` | Littelfuse | To Do | — |
| `SMBJ58A` | Littelfuse | To Do | — |
| `SMAJ5.0A` | Littelfuse | To Do | — |
| `SMAJ12A` | Littelfuse | To Do | — |
| `P6KE6.8A` | Littelfuse | To Do | — |
| `P6KE18A` | Littelfuse | To Do | — |
| `USBLC6-2` | STMicroelectronics | To Do | — |
| `ESD9B5.0ST5G` | onsemi | To Do | — |
| `PESD5V0S1BA` | Nexperia | To Do | — |
| `TPD2EUSB30` | Texas Instruments | To Do | — |
| `TPD4E05U06` | Texas Instruments | To Do | — |
| `ESDA6V1W5` | STMicroelectronics | To Do | — |
| `SMF05C` | Semtech | To Do | — |
| `PC817` | Sharp | To Do | — |
| `LTV-817` | Lite-On | To Do | — |
| `4N25` | Vishay | To Do | — |
| `4N35` | Vishay | To Do | — |
| `6N137` | Broadcom | To Do | — |
| `HCPL-0600` | Broadcom | To Do | — |
| `TLP291` | Toshiba | To Do | — |
| `TLP281` | Toshiba | To Do | — |
| `MOC3021` | onsemi | To Do | — |
| `MOC3063` | onsemi | To Do | — |
| `MOC3041` | onsemi | To Do | — |
| `LTV-3120` | Lite-On | To Do | — |
| `ISO7720` | Texas Instruments | To Do | — |
| `ADuM1200` | Analog Devices | To Do | — |
| `ADuM1250` | Analog Devices | To Do | — |
| `TLP350` | Toshiba | To Do | — |
| `NUP2105LT1G` | onsemi | Verified | `Package_TO_SOT_SMD:SOT-23` |
| `SMBJ16A` | Vishay | IA Extracted | `Diode_SMD:D_SMB` |

## Displays, LED drivers, audio and user-interface ICs (`audio-display`)

| MPN | Manufacturer | Status | Footprint |
| :--- | :--- | :---: | :--- |
| `MAX7219CNG` | Analog Devices | IA Extracted | `Package_DIP:DIP-24_W7.62mm` |
| `HT16K33` | Holtek | To Do | — |
| `TM1637` | Titan Micro | To Do | — |
| `TM1638` | Titan Micro | To Do | — |
| `MAX6955` | Analog Devices | To Do | — |
| `TLC5940NT` | Texas Instruments | To Do | — |
| `TLC5947` | Texas Instruments | To Do | — |
| `PCA9685` | NXP Semiconductors | IA Extracted | `Package_SO:TSSOP-28_4.4x9.7mm_P0.65mm` |
| `IS31FL3731` | Lumissil | To Do | — |
| `IS31FL3236` | Lumissil | To Do | — |
| `LPD8806` | LPD | To Do | — |
| `WS2811` | Worldsemi | To Do | — |
| `WS2812B` | Worldsemi | To Do | — |
| `SK6812` | OPSCO | To Do | — |
| `APA102` | Shenzhen LED Color | To Do | — |
| `MAX98357A` | Analog Devices | To Do | — |
| `PAM8403` | Diodes Incorporated | To Do | — |
| `PAM8610` | Diodes Incorporated | To Do | — |
| `TPA3116D2` | Texas Instruments | To Do | — |
| `TPA3118D2` | Texas Instruments | To Do | — |
| `TPA2016D2` | Texas Instruments | To Do | — |
| `LM386N-1` | Texas Instruments | To Do | — |
| `TDA2030A` | STMicroelectronics | To Do | — |
| `TDA2822M` | STMicroelectronics | To Do | — |
| `TDA7052A` | NXP Semiconductors | To Do | — |
| `TDA7492P` | STMicroelectronics | To Do | — |
| `PT2314` | Princeton Technology | To Do | — |
| `MCP6002 audio preamp` | Microchip | To Do | — |
| `PCM5102A` | Texas Instruments | Verified | `Package_SO:Texas_PW0020A_TSSOP-20_4.4x6.5mm_P0.65mm` |
| `PCM1808` | Texas Instruments | To Do | — |
| `VS1053B` | VLSI Solution | To Do | — |
| `DFPlayer Mini` | Generic module | To Do | — |
| `MAX1701` | Analog Devices | To Do | — |
| `CH455G` | WCH | To Do | — |
| `HT1621` | Holtek | To Do | — |
| `TM1637 display module` | Generic module | To Do | — |
| `SSD1306` | Solomon Systech | To Do | — |
| `SH1106` | Sino Wealth | To Do | — |
| `ST7735S` | Sitronix | To Do | — |
| `ILI9341` | Ilitek | To Do | — |
| `ILI9488` | Ilitek | To Do | — |
| `ST7789V` | Sitronix | To Do | — |
| `SSD1327` | Solomon Systech | To Do | — |
| `UC1701` | Ultrachip | To Do | — |
| `MAX6954` | Analog Devices | To Do | — |
| `TLC59282` | Texas Instruments | To Do | — |
| `IS31FL3216` | Lumissil | To Do | — |
| `PCA9633` | NXP Semiconductors | To Do | — |
| `LP5036` | Texas Instruments | To Do | — |
| `DRV2605L` | Texas Instruments | To Do | — |
| `TPA6132A2RTE` | Texas Instruments | Verified | `Package_DFN_QFN:WQFN-16-1EP_3x3mm_P0.5mm_EP1.68x1.68mm` |
