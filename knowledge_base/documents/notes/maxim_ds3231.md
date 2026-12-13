---
source_id: maxim_ds3231
title: "DS3231: Extremely Accurate I2C-Integrated RTC/TCXO/Crystal (Datasheet Rev 10, 19-5170)"
authors: ["Analog Devices / Maxim Integrated"]
year: 2015
publisher: "Analog Devices / Maxim Integrated"
doi: null
url: "https://www.analog.com/en/products/ds3231.html"
document_type: curated_summary
topics: [monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Official datasheet for the Analog Devices / Maxim Integrated `DS3231` temperature-compensated real-time clock used on HW-2 I2C Bus B (`0x68`). It specifies `+/- 2 ppm` timekeeping drift (`0-40 degC`), automatic `VBAT` coin-cell switchover during main-battery depletion or reboot, Oscillator Stop Flag (`OSF`) integrity checking, and 400 kHz I2C register access.

# Key findings

- `+/- 2 ppm` TCXO stability limits autonomous offline clock drift to `~0.17 s/day`, preserving accurate UTC timestamps across extended Wi-Fi outages and `LittleFS` history backfills.
- The Oscillator Stop Flag (`OSF`) unambiguously detects uninitialized or battery-lost RTC state so firmware never emits bogus calendar timestamps as trusted `rtc` time.
- Fixed `0x68` I2C address requires strapping the companion `MPU-6050` on `Wire1` to `0x69` (`AD0 = 3.3 V`).

# Relevance to HW-2

Critical for offline-first spaceflight telemetry integrity: timestamps every 1 Hz vital packet, `LittleFS` offline ring-buffer record, SOS trigger, and local crew reminder when base-station NTP is unreachable, and enforces `+/- 0.5 s` reference sync in [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md).

# Limitations

Sub-second precision is not stored in BCD registers, and commercial `ZS-042` carrier boards bundle a `0x57` EEPROM (isolated on I2C-B away from `MAX30102`) plus a charging diode that must be disabled when using primary `CR2032` cells.
