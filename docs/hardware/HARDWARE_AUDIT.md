# Phase 1 — Hardware & Repository Audit Report

**Date:** 2026-12-09 · **Auditor:** HW-2 engineering team (AI-assisted) · **Status:** complete for desk audit; physical verification items listed in §6 are OPEN.

## 1. Repository audit

| Item | Finding |
|---|---|
| Workspace `starforge/` | **Empty** at audit time. No existing firmware, backend, or documentation to preserve. |
| Owner instruction | "You are building this project from scratch." |
| Hardware photographs | **Not provided** in the workspace. Microphone breakout, TFT controller and RTC board variant could therefore **not** be visually verified (see §6). |
| Consequence | Every hardware assumption that could not be verified is (a) made configurable in firmware (`firmware/include/hw_config.h` / `platformio.ini` build flags) and (b) listed as an open verification item. |

## 2. Base-computer toolchain audit (development PC)

| Tool | Found | Use |
|---|---|---|
| Python 3.12.10 | ✔ (FastAPI, SQLAlchemy 2, pydantic 2, pytest, numpy, PyJWT, bcrypt, sentence-transformers present) | Backend, AI, scripts |
| Node.js 25.8 / npm 11 / pnpm | ✔ | Dashboard & mobile PWA |
| Docker 29.9 | ✔ | PostgreSQL, Mosquitto, Qdrant, full stack |
| Ollama 0.40.14 | ✔ models `qwen2.5:1.5b`, `qwen3.5:2b-q4_K_M` | Local LLM |
| GPU | NVIDIA RTX 4050 Laptop, 6 GB VRAM | LLM up to ~7B Q4 fits; 3B recommended for latency |
| PlatformIO / arduino-cli | ✘ (to be installed) | Firmware build |
| Flutter / Java / Android SDK | ✘ | → mobile implemented as React PWA + Capacitor Android wrapper (see docs/architecture/SOFTWARE_ARCHITECTURE.md) |
| MinGW g++ | present but fails in sandbox (DLL relocation) | Host unit tests of firmware core run via Docker gcc image or PlatformIO `native` |

## 3. Bus and address map (resolved)

ESP32 has two hardware I²C controllers; the specified wiring uses both.

| Bus | Controller | SDA | SCL | Devices | 7-bit addresses | Conflict? |
|---|---|---|---|---|---|---|
| I2C-A | `Wire` (I2C0) | GPIO32 | GPIO33 | MAX30102, MAX30205, MPU6050 (AD0 = GND) | 0x57, 0x48–0x4F (strap-dependent), 0x68 | None — addresses are distinct on this bus. |
| I2C-B | `Wire1` (I2C1) | GPIO25 | GPIO26 | DS3231 RTC and optional AT24C32 EEPROM on the RTC board | 0x68, 0x57 | None — the RTC and MPU6050 can both use 0x68 because they are on separate buses; the EEPROM's 0x57 is separate from the MAX30102's bus. |

Notes:
* The MPU6050 must be on GPIO32/33 with AD0 low (bus address 0x68). Keep the DS3231 RTC board on GPIO25/26; the RTC chip itself is also 0x68. The RTC board's optional EEPROM is the device at 0x57, not the RTC clock. WHO_AM_I register 0x75 identifies the MPU6050 as 0x68.
* Many ZS-042 DS3231 boards contain a CR2032 **charging circuit** (200 Ω + diode) intended for rechargeable LIR2032 cells. With a non-rechargeable CR2032 the resistor/diode should be removed. Verify on the actual board.
* Several low-cost MAX30102 breakouts pull SDA/SCL up to **1.8 V** through on-board resistors; on a shared 3.3 V bus this can cause marginal logic levels. Firmware reports `DISCONNECTED`/I²C error counts; troubleshooting is in docs/hardware/TROUBLESHOOTING.md.
* Bus speed: 100 kHz on both I2C buses for stable operation with the current wearable jumper-wire harness.

## 4. SPI bus (TFT + touch)

| Signal | GPIO | Shared by |
|---|---|---|
| SCK | 18 | TFT + touch (T_CLK) |
| MOSI | 23 | TFT + touch (T_DIN) |
| MISO | 19 | TFT + touch (T_DO) |
| TFT CS | 5 | TFT only (strapping pin — fine as CS, high at boot) |
| TFT DC | 2 | TFT only (strapping pin + on-board LED on DevKit V1 — must not be held high during flashing; display modules do not drive it, OK) |
| TFT RST | 4 | TFT only |
| Touch CS | 21 | touch only |
| Touch IRQ | 22 | touch only (active-low pen interrupt) |

**Controller assumption (UNVERIFIED):** the pin labels `T_CLK/T_CS/T_DIN/T_DO/T_IRQ` + `LED` match
the common 2.4"/2.8"/3.2" red SPI modules with **ILI9341 (240×320)** + **XPT2046** resistive touch.
Firmware default: `ILI9341_DRIVER`, alternatives selectable by build flag (`ST7789_DRIVER`, `ILI9488_DRIVER`).
SPI clocks: TFT 40 MHz write / 16 MHz read; XPT2046 2.5 MHz (TFT_eSPI switches automatically).

## 5. Final GPIO allocation (DevKit V1, ESP32-WROOM-32)

| GPIO | Function | Direction | Notes |
|---|---|---|---|
| 2 | TFT DC | out | strapping |
| 4 | TFT RESET | out | |
| 5 | TFT CS | out | strapping |
| 18 / 23 / 19 | SPI SCK / MOSI / MISO | | shared |
| 21 | Touch CS | out | |
| 22 | Touch IRQ | in | |
| 32 / 33 | I2C-A SDA / SCL | od | MAX30102@0x57, MAX30205@0x48..0x4F, MPU6050@0x68 |
| 25 / 26 | I2C-B SDA / SCL | od | DS3231 RTC@0x68, optional AT24C32 EEPROM@0x57 |
| **13** | **SOS button** (to GND, internal pull-up + 10 kΩ external recommended + 100 nF debounce) | in | new allocation |
| **27** | **Audio out** — LEDC PWM 312.5 kHz/8-bit → RC low-pass → PAM8403 L-IN | out | new allocation. GPIO25/26 (internal DAC) are occupied by I2C-B, therefore PWM audio is used |
| **17** | **Alarm buzzer control** — 2.4 kHz PWM transistor-driver input | out | passive buzzer for SOS and reminder tones; do not drive an unknown buzzer directly from ESP32 GPIO |
| **14** | I²S microphone BCLK/SCK | out | new allocation (if I²S mic) |
| **16** | I²S microphone WS/LRCL | out | new allocation (if I²S mic) |
| **34** | I²S microphone SD/DOUT | in | input-only pin, ideal for data-in |
| **35** | Battery voltage sense (100 kΩ/100 kΩ divider) | ADC1_CH7 | new allocation; ADC1 works with Wi-Fi on (ADC2 does not) |
| **36 (VP)** | Analog microphone output (alternative to I²S: MAX9814/MAX4466) | ADC1_CH0 | only if mic is analog |
| **39 (VN)** | TP4056 CHRG status (optional, open-drain, needs external 100 kΩ pull-up) | in | optional |
| 0 | BOOT button: short tap starts monitoring; hold starts push-to-talk after boot | in | GPIO0 is a strap pin; do not hold during reset |
| 12, 15 | **not used** | | strapping pins (GPIO12 high at boot breaks flash voltage) |
No existing wiring was changed. The additions use previously unused pins (13, 14, 16, 17, 27, 34, 35, 36, 39).

### Buzzer wiring (GPIO17)

Use a small NPN transistor driver (2N2222/BC547): buzzer `+` to its rated supply, buzzer `−` to the transistor collector, emitter to GND, GPIO17 through a 1 kΩ resistor to the base, and a 10 kΩ base-to-GND pull-down. Tie the buzzer supply ground to ESP32 GND. GPIO17 outputs a 2.4 kHz PWM tone during each beep. Add a diode across a magnetic buzzer coil (cathode to `+`); a piezo buzzer does not need the diode. GPIO27 remains the audio amplifier signal and is not the buzzer pin.

## 6. Open physical-verification items (must be closed on the bench)

| # | Item | How to verify | Firmware impact |
|---|---|---|---|
| H1 | Microphone breakout model (photos not supplied) | Read silkscreen: INMP441/ICS-43434 (I²S: SCK, WS, SD, L/R pins), SPH0645 (BCLK, LRCL, DOUT, SEL), MAX9814/MAX4466 (analog OUT, GAIN/AR pins) | `HW2_MIC_TYPE=I2S_INMP441` (default) / `I2S_SPH0645` / `ANALOG` |
| H2 | TFT controller | Run `firmware` diagnostic `diag tft` — reads ID registers (ILI9341 RDDID 0x04 / RDID4 0xD3 → 0x9341) | build flag |
| H3 | MAX30205 address straps | `diag i2c` scan | auto-detect 0x48–0x4F |
| H4 | RTC board EEPROM + charging circuit | visual + `diag i2c` (0x57 on bus B) | none (EEPROM unused by default) |
| H5 | Speaker power rating & impedance | label on magnet; PAM8403 delivers up to ~3 W into 4 Ω at 5 V, ~1.5 W into 8 Ω — limit volume if speaker rated < 1 W | `HW2_AUDIO_MAX_VOLUME` |
| H6 | Supply topology for PAM8403 5 V | measure 5 V rail under audio load; PAM8403 must **not** be fed from the ESP32 3.3 V pin | none |
| H7 | MAX30102 pull-up voltage | measure SDA idle voltage (expect 3.3 V) | none |
| H8 | Battery & charger | identify cell capacity (mAh) and charger IC | `HW2_BATTERY_MAH`, divider ratio |

## 7. Risks recorded

1. Accelerometer-based orientation relies on gravity; in microgravity pitch/roll from the accelerometer are undefined — firmware reports gyro-integrated relative orientation and flags `orientation_ref="gravity"|"none"`.
2. MAX30102 SpO2 uses the generic ratio-of-ratios curve and is **uncalibrated** (`calibrated:false`) until a calibration against a reference oximeter is performed (docs/biomedical/VALIDATION_PROTOCOL.md).
3. MAX30205 measures **skin** temperature at the wrist, not core temperature.
4. Shared SPI between TFT and touch requires all SPI access from one task (UI task) — enforced by firmware architecture.
