---
source_id: maxim_max30102
title: "MAX30102: High-Sensitivity Pulse Oximeter and Heart-Rate Sensor for Wearable Health (Datasheet Rev 1, 19-7740)"
authors: ["Analog Devices / Maxim Integrated"]
year: 2018
publisher: "Analog Devices / Maxim Integrated"
doi: null
url: "https://www.analog.com/en/products/max30102.html"
document_type: curated_summary
topics: [heart_rate_monitoring, spo2_monitoring, monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Official semiconductor datasheet for the Analog Devices / Maxim Integrated `MAX30102` integrated optical reflectance module used on HW-2 I2C Bus A (`0x57`). It specifies optical wavelengths (`660 nm` red, `880 nm` IR), 18-bit continuous-time sigma-delta ADC characteristics, 32-sample FIFO registers, programmable LED currents/pulse widths, shutdown power modes (`0.7 uA` typ), and ambient-light-cancellation front-end behavior.

# Key findings

- Operates at fixed 7-bit I2C address `0x57` (up to 400 kHz Fast-mode), which collides with `AT24C32` RTC module EEPROMs unless isolated onto a separate ESP32 I2C controller (`Wire` vs `Wire1`).
- Supports 18-bit ADC resolution at `411 us` pulse width and 100 sps sampling with ambient-light cancellation up to track-and-hold limits.
- Software shutdown bit (`SHDN`) reduces standby current below `1 uA`, enabling aggressive wearable power management when off-wrist.

# Relevance to HW-2

Governs HW-2's `MAX30102` driver configuration (I2C-A GPIO32/33 isolated from RTC `0x57` EEPROM on I2C-B, 100 Hz FIFO burst reads, ADC saturation detection at rail counts -> `SATURATED`, low-IR-DC contact threshold -> `NO_CONTACT`, and uncalibrated red/IR ratio-of-ratios flagging).

# Limitations

The IC outputs raw uncalibrated photon counts only; LED center-wavelength manufacturing tolerances (`650-670 nm` red, `870-900 nm` IR) and mechanical housing crosstalk require physical optical shielding and per-probe empirical offset checks.
