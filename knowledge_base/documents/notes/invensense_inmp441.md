---
source_id: invensense_inmp441
title: "INMP441: Omnidirectional Microphone with Bottom Port and I2S Digital Output (Datasheet Rev 1.1, DS-INMP441-00)"
authors: ["TDK InvenSense"]
year: 2014
publisher: "TDK InvenSense"
doi: null
url: "https://invensense.tdk.com/wp-content/uploads/2015/02/INMP441.pdf"
document_type: curated_summary
topics: [monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Official datasheet for the TDK InvenSense `INMP441` digital I2S MEMS microphone supported as the default voice-capture front end on HW-2 (`GPIO14` BCLK, `GPIO16` WS, `GPIO34` SD). It specifies I2S timing (`64 * f_s` bit clock), 24-bit two's-complement data framing, `61 dBA` SNR, `-26 dBFS` sensitivity, `1.4 mA` active supply current, and automatic low-power sleep (`< 15 uA`) when clocks stop.

# Key findings

- Direct 24-bit I2S digital output avoids ESP32 ADC non-linearity and 2.4 GHz Wi-Fi RF packet-burst hum common on analog electret breakouts.
- Stopping the I2S bit clock (`SCK`) between push-to-talk queries automatically drops microphone current from `1.4 mA` to `< 15 uA`.
- Wide `60 Hz - 15 kHz` passband and `61 dBA` SNR provide clean `16 kHz` PCM speech frames for local Whisper/Faster-Whisper STT transcription.

# Relevance to HW-2

Defines HW-2's primary push-to-talk voice assistant and hands-free query hardware interface (`HW2_MIC_TYPE=I2S_INMP441` in [HARDWARE_AUDIT.md](file:///c:/Users/moham/Desktop/starforge/docs/hardware/HARDWARE_AUDIT.md)), enabling low-power on-demand `16 kHz` audio streaming to `ai.speech.stt` while keeping `GPIO36 (ADC1_CH0)` available as a configurable analog fallback.

# Limitations

Physical microphone breakout model on the bench remains an open visual verification item (`H1` in `HARDWARE_AUDIT.md`), so firmware abstracts `I2S_INMP441`, `I2S_SPH0645`, and `ANALOG` behind compile-time/runtime configuration.
