---
source_id: maxim_max30205
title: "MAX30205: Human Body Temperature Sensor (Datasheet Rev 0, 19-8504)"
authors: ["Analog Devices / Maxim Integrated"]
year: 2016
publisher: "Analog Devices / Maxim Integrated"
doi: null
url: "https://www.analog.com/en/products/max30205.html"
document_type: curated_summary
topics: [thermoregulation, monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Official datasheet for the Analog Devices / Maxim Integrated `MAX30205` high-accuracy digital human-body temperature sensor on HW-2 I2C Bus A. It details the 16-bit sigma-delta temperature register (`0.00390625 degC/LSB`), `+/- 0.1 degC` factory accuracy in the `37-39 degC` band, one-shot low-power conversion mode, `OS` overtemperature comparator, I2C address strapping (`0x48-0x4F` standard binary straps), and PCB thermal-layout recommendations.

# Key findings

- Achieves `+/- 0.1 degC` accuracy between `37 degC` and `39 degC` (`+/- 0.25 degC` across normal wrist skin temperatures `28-36 degC`) with 16-bit two's-complement output.
- Supports one-shot shutdown conversions (`50 ms` max conversion time), cutting average current from `600 uA` to `< 5 uA` at 1 Hz polling.
- Die temperature tracks skin temperature only when thermally decoupled from heat-dissipating LEDs (`MAX30102`) and Wi-Fi radios (`ESP32`).

# Relevance to HW-2

Guides HW-2 firmware auto-discovery of `MAX30205` across `0x48-0x4F` on I2C-A, 1 Hz one-shot temperature sampling, 180-second equilibration warm-up in [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md), `T_stale = 30 s` freshness window, and mandatory labeling of every reading as wrist `skin` temperature rather than core temperature.

# Limitations

Die-level `+/- 0.1 degC` accuracy does not eliminate skin-to-PCB contact thermal resistance, strap looseness, or convective ambient cooling, which shift measured wrist skin temperature by several degrees relative to core body temperature.
