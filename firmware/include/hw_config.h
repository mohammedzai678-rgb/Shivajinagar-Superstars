#pragma once

// ============================================================================
// HW-2 "Astronaut Vitals Wearable" — Hardware Configuration & Pin Allocation
// Normative reference: docs/hardware/HARDWARE_AUDIT.md §3, §4, §5
// ============================================================================

#include <Arduino.h>

#ifndef HW2_FW_VERSION
#define HW2_FW_VERSION "1.0.0"
#endif

// Microphone breakout selection (Open verification item H1)
// Note: esp32-hal-gpio.h already defines ANALOG as 0xC0.
#define I2S_INMP441 1
#define I2S_SPH0645 2
#ifndef ANALOG
#define ANALOG      0xC0
#endif

#ifndef HW2_MIC_TYPE
#define HW2_MIC_TYPE I2S_INMP441
#endif

namespace hw2_cfg {

// ---- I2C Bus A (Wire / I2C0): optical, skin temp, and MPU6050 ---------------
constexpr int kPinI2cASda        = 32;
constexpr int kPinI2cAScl        = 33;
constexpr uint32_t kI2cAFreqHz   = 100000;  // 100 kHz for long wearable leads and shared sensors
constexpr uint8_t kAddrMax30102  = 0x57;
constexpr uint8_t kAddrMax30205Min = 0x48;
constexpr uint8_t kAddrMax30205Max = 0x4F;
constexpr uint8_t kAddrMpu6050   = 0x68;    // AD0 low; shares Bus A with distinct-address sensors

// ---- I2C Bus B (Wire1 / I2C1): RTC board only -------------------------------
constexpr int kPinI2cBSda        = 25;
constexpr int kPinI2cBScl        = 26;
constexpr uint32_t kI2cBFreqHz   = 100000;  // Conservative rate for short RTC/IMU leads
constexpr uint8_t kAddrDs3231    = 0x68;
constexpr uint8_t kAddrAt24c32   = 0x57;    // Optional EEPROM on ZS-042 RTC boards

// ---- Shared SPI Bus (TFT + XPT2046 Touch) — Owned ONLY by UITask -----------
constexpr int kPinSpiSck         = 18;
constexpr int kPinSpiMosi        = 23;
constexpr int kPinSpiMiso        = 19;
constexpr int kPinTftCs          = 5;
constexpr int kPinTftDc          = 2;
constexpr int kPinTftRst         = 4;
constexpr int kPinTouchCs        = 21;
constexpr int kPinTouchIrq       = 22;      // Active-low pen interrupt

constexpr uint16_t kScreenWidth  = 320;     // Landscape 320x240
constexpr uint16_t kScreenHeight = 240;

// ---- Buttons ---------------------------------------------------------------
constexpr int kPinSosButton      = 13;      // Active-low to GND (INPUT_PULLUP)
constexpr int kPinBootPttButton  = 0;       // Optional hardware Push-to-Talk after boot

// ---- Audio Output (GPIO27 -> RC LPF -> PAM8403; direct piezo alerts) --------
constexpr int kPinAudioPwmOut    = 27;      // Also drives direct 2.4 kHz piezo alert tones
constexpr int kAudioLedcChannel  = 0;
constexpr uint32_t kAudioPwmFreq = 312500;  // 312.5 kHz carrier (80 MHz / 256)
constexpr uint8_t kAudioPwmBits  = 8;       // 0..255 duty
#ifndef HW2_AUDIO_MAX_VOLUME
#define HW2_AUDIO_MAX_VOLUME 80             // Safe default % for <= 1W speaker (item H5)
#endif
// ---- Audio Input (I2S Digital Mic or ADC1 Analog Mic) ----------------------
constexpr int kPinI2sMicBclk     = 14;
constexpr int kPinI2sMicWs       = 16;
constexpr int kPinI2sMicSd       = 34;      // Input-only GPIO34
constexpr int kPinAnalogMicAdc   = 36;      // VP / ADC1_CH0 (works with Wi-Fi enabled)
constexpr uint32_t kAudioSampleRateHz = 16000;

// ---- Power & Battery Telemetry (ADC1 works while Wi-Fi is active) ----------
constexpr int kPinBatteryAdc     = 35;      // ADC1_CH7 via 100k/100k divider
constexpr float kBatteryDividerRatio = 2.0f;
constexpr int kPinChargeStatus   = 39;      // VN / optional TP4056 open-drain CHRG#
#ifndef HW2_ENABLE_CHRG_PIN
#define HW2_ENABLE_CHRG_PIN 0               // Set 1 once external 100k pull-up verified (H8)
#endif
#ifndef HW2_BATTERY_MAH
#define HW2_BATTERY_MAH 1000
#endif

// ---- FreeRTOS Task Priorities & Core Pinning -------------------------------
constexpr UBaseType_t kPrioSosTask     = 6;  // Highest priority emergency handler
constexpr UBaseType_t kPrioSensorTask  = 5;  // Real-time 100 Hz PPG / 50 Hz IMU DSP
constexpr UBaseType_t kPrioAudioTask   = 4;  // 16 kHz audio streaming when active
constexpr UBaseType_t kPrioUiTask      = 3;  // Exclusive SPI TFT + Touch owner
constexpr UBaseType_t kPrioCommsTask   = 3;  // Wi-Fi + MQTT / HTTP transport
constexpr UBaseType_t kPrioStorageTask = 2;  // LittleFS outbox/history persistence

constexpr BaseType_t kCoreApp    = 1;        // SensorTask + UITask + SosTask
constexpr BaseType_t kCoreComms  = 0;        // CommsTask + StorageTask + Audio HTTP

// ---- Protocol & Buffer Limits ----------------------------------------------
constexpr size_t kMqttBufferSize = 2048;     // PROTOCOL.md §3 max envelope 2048 B

}  // namespace hw2_cfg
