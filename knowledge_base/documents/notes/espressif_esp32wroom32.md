---
source_id: espressif_esp32wroom32
title: "ESP32-WROOM-32 Datasheet (Version 3.4)"
authors: ["Espressif Systems"]
year: 2023
publisher: "Espressif Systems"
doi: null
url: "https://www.espressif.com/en/products/modules/esp32"
document_type: curated_summary
topics: [monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Official module datasheet for the Espressif `ESP32-WROOM-32` dual-core Wi-Fi/BLE microcontroller module powering the HW-2 wearable prototype. It documents dual Xtensa LX6 cores, memory architecture (`520 KB` SRAM, `4 MB` SPI flash), peripheral multiplexing (two I2C masters, VSPI/HSPI, I2S, LEDC PWM), strapping-pin boot rules, `ADC1` vs `ADC2` Wi-Fi contention, and RF current profiles.

# Key findings

- Dual hardware I2C controllers (`Wire` and `Wire1`) cleanly separate `MAX30102` (`0x57`) from `ZS-042` RTC EEPROM (`0x57`) and `MPU6050` (`0x69`).
- `ADC2` is disabled whenever the Wi-Fi driver is active, mandating `ADC1` pins (`GPIO35` battery divider, `GPIO36` optional analog mic) for analog sensing.
- `GPIO12` (MTDI) must remain untouched at boot to prevent switching internal flash VDD_SDIO to 1.8 V and bricking 3.3 V flash boot.

# Relevance to HW-2

Validates every pin assignment, FreeRTOS dual-core task split (deterministic 100 Hz sensor/alert loop vs UI/MQTT tasks), `LittleFS` offline flash backfill, and Wi-Fi modem-sleep power budget documented in [HARDWARE_AUDIT.md](file:///c:/Users/moham/Desktop/starforge/docs/hardware/HARDWARE_AUDIT.md).

# Limitations

High Wi-Fi RF peak currents (`> 200 mA`) require low-ESR bulk decoupling on the `3.3 V` rail and honest disclosure that continuous 1 Hz Wi-Fi streaming battery runtime awaits physical bench measurement.
