# HW-2 Hardware Architecture

**Target MCU:** ESP32 DevKit V1 (`ESP32-WROOM-32`, Dual-Core Xtensa LX6 @ 240 MHz, 520 KB SRAM, 4 MB SPI Flash)  
**Reference Audit:** [HARDWARE_AUDIT.md](file:///c:/Users/moham/Desktop/starforge/docs/hardware/HARDWARE_AUDIT.md)

---

## 1. Bus Topology & Electrical Partitioning

The hardware architecture partitions peripherals across two independent hardware I²C controllers, one shared high-speed VSPI bus with dedicated chip-selects, a dedicated PWM audio output stage, an I²S (or ADC1) microphone input stage, and ADC1 battery telemetry.

```mermaid
flowchart LR
    subgraph ESP32["ESP32 DevKit V1 (3.3V Logic)"]
        I2C0["I2C0 (Wire)<br/>SDA: GPIO32 · SCL: GPIO33<br/>100 kHz"]
        I2C1["I2C1 (Wire1)<br/>SDA: GPIO25 · SCL: GPIO26<br/>100 kHz"]
        SPI["VSPI Bus<br/>SCK: 18 · MOSI: 23 · MISO: 19"]
        AUDIO_IO["Audio & Controls<br/>PWM: GPIO27 · Buzzer: GPIO17 · SOS: GPIO13<br/>I2S: 14, 16, 34 (or ADC: 36)"]
        PWR_ADC["Power Sense<br/>VBAT ADC1: GPIO35 · CHRG: GPIO39"]
    end

    subgraph BUSA["Physiological Sensor Bus (I2C-A)"]
        MAX102["MAX30102 PPG<br/>Addr: 0x57<br/>HR & SpO2"]
        MAX205["MAX30205 Skin Temp<br/>Addr: 0x48..0x4F"]
        MPU["MPU6050 6-Axis IMU<br/>AD0=GND -> Addr: 0x68"]
    end

    subgraph BUSB["Timekeeping Bus (I2C-B)"]
        RTC["DS3231 TCXO RTC<br/>Addr: 0x68 (+ AT24C32 0x57)"]
    end

    subgraph DISPLAY["Touchscreen Display Assembly"]
        TFT["TFT LCD (ILI9341 Default)<br/>CS: GPIO5 · DC: GPIO2 · RST: GPIO4"]
        TCH["XPT2046 Touch Controller<br/>T_CS: GPIO21 · T_IRQ: GPIO22"]
    end

    subgraph AUDIO["Audio Subsystem"]
        MIC["Digital I2S Mic (INMP441)<br/>or Analog Mic (MAX9814)"]
        LPF["RC Low-Pass + AC Couple<br/>1 kOhm / 10 nF + 1 uF"]
        PAM["PAM8403 Class-D Amp<br/>Regulated 5V Rail (NOT 3.3V)"]
        SPK["8 Ohm Speaker<br/>Bridge-Tied Load (BTL)"]
    end

    I2C0 --- MAX102
    I2C0 --- MAX205
    I2C0 --- MPU
    I2C1 --- RTC
    SPI --- TFT
    SPI --- TCH
    AUDIO_IO --- MIC
    AUDIO_IO --> LPF --> PAM --> SPK
```

---

## 2. Why Dual I²C Buses Are Used

The wiring places the optical/skin sensors and MPU6050 on `GPIO32`/`GPIO33` (`I2C-A`) and the RTC board on `GPIO25`/`GPIO26` (`I2C-B`). This lets each bus reuse addresses safely while keeping the two `0x68` devices separate:

1. **Zero Address Collision With On-Module EEPROM:** Many DS3231 breakout modules (such as the ZS-042) include an `AT24C32` EEPROM strapped to `0x57`—the exact fixed I²C address of the `MAX30102`. Keeping `MAX30102` on `I2C-A` and `DS3231`/`AT24C32` on `I2C-B` eliminates the `0x57` conflict completely without desoldering EEPROM address pins.
2. **MPU6050 / DS3231 Coexistence:** Both chips use bus address `0x68`, so they must be attached to separate I2C buses. The MPU6050 goes on I2C-A; the DS3231 RTC remains on I2C-B. The RTC board's `0x57` device is its optional AT24C32 EEPROM.
3. **Fault & Pull-Up Isolation:** The RTC bus remains independent so optical-probe faults do not stall RTC access. The MPU shares I2C-A at its distinct address; firmware retries its identity probe without resetting the other sensors.

---

## 3. Pin Constraints & ESP32 Hardware Nuances

* **Internal DAC Pins Occupied (`GPIO25`/`GPIO26`):** Because the ESP32's hardware 8-bit DAC channels (`DAC1 = GPIO25`, `DAC2 = GPIO26`) are dedicated to `I2C-B`, audio output uses high-frequency **LEDC PWM (`312.5 kHz`, 8-bit) on `GPIO27`**, filtered by an external passive RC low-pass network (`fc ≈ 15.9 kHz`) and AC-coupled into the `PAM8403`.
* **Alarm Buzzer (`GPIO17`):** A dedicated 2.4 kHz PWM output drives a transistor stage for passive-buzzer SOS and reminder tones. Use an NPN transistor, a 1 kΩ base resistor, a 10 kΩ base pull-down, and a common ground; connect the buzzer supply to its rated rail. Add a flyback diode for a magnetic buzzer. GPIO27 remains reserved for the filtered speaker audio path.
* **ADC1 Selection With Wi-Fi Active:** ESP32 `ADC2` cannot be used while the Wi-Fi radio driver is active. All analog measurements—battery divider (`GPIO35`, `ADC1_CH7`) and optional analog microphone (`GPIO36`, `ADC1_CH0`)—are strictly assigned to **ADC1** input-only pins.
* **Boot Strapping Pins Protected:** `GPIO12` (MTDI flash voltage select) and `GPIO15` (MTDO) are left unconnected. `GPIO2` (`TFT_DC`) and `GPIO5` (`TFT_CS`) are strapping pins compatible with SPI display modules because neither pulls `GPIO2` high during reset. `GPIO0` is sampled only after boot completes if configured as an optional push-to-talk button.
* **Shared SPI Contention Prevention:** `ILI9341` (40 MHz SPI write) and `XPT2046` (2.5 MHz SPI read/write) share `SCK`/`MOSI`/`MISO` with independent chip selects (`GPIO5` and `GPIO21`). All SPI transactions are confined to a single FreeRTOS task (`UITask` pinned to Core 1), eliminating bus race conditions without per-pixel mutex overhead.

---

## 4. Power Domain Architecture & Electrical Safety Rules

| Rail | Source | Supplied Subsystems | Critical Engineering Rule |
|---|---|---|---|
| **5.0 V Audio / USB Rail** | Regulated 5 V Boost / USB VBUS | `PAM8403` Class-D Amplifier (`5V` pin) | **Never** power `PAM8403` from the ESP32 `3.3V` regulator pin; peak speaker transients cause brownout resets. |
| **3.3 V Logic & Sensor Rail** | Low-dropout 3.3 V regulator (≥ 600 mA) | ESP32, `MAX30102`, `MAX30205`, `MPU6050`, `DS3231`, TFT + Touch, Microphone | Star-ground analog/audio return and digital ground at the regulator bulk capacitor. |
| **VBAT (3.0–4.2 V Li-Ion/LiPo)** | Single-cell protected LiPo + charger | Boost/LDO input + `100 kΩ / 100 kΩ` sense divider to `GPIO35` | Include `100 nF` filter capacitor at `GPIO35` for low-impedance ADC sampling. |

> [!CAUTION]
> **Bridge-Tied Load (BTL) Speaker Outputs:** Both `OUTL+`/`OUTL-` (and `OUTR+`/`OUTR-`) of the `PAM8403` are actively driven H-bridge outputs biased at `VDD/2`. **Never** connect either speaker terminal to ESP32 `GND` or `AGND`; doing so shorts the amplifier half-bridge and permanently damages the IC.

---

## 5. Open Bench Verification Matrix

Because physical hardware photographs were not present in the workspace during initial build, firmware provides compile-time flags (`firmware/include/hw_config.h` and `platformio.ini`) and serial diagnostic commands (`diag i2c`, `diag tft`, `diag sensors`) to close all hardware verification items (`H1`–`H8` in [HARDWARE_AUDIT.md](file:///c:/Users/moham/Desktop/starforge/docs/hardware/HARDWARE_AUDIT.md)) prior to human wear trials.
