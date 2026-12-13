---
source_id: diodes_pam8403
title: "PAM8403: Filterless 3W Class-D Stereo Audio Amplifier (Datasheet Rev 2-3)"
authors: ["Diodes Incorporated"]
year: 2012
publisher: "Diodes Incorporated"
doi: null
url: "https://www.diodes.com/part/view/PAM8403/"
document_type: curated_summary
topics: [monitoring_technologies, space_medicine_emergency]
verification_status: verified
---
# Summary

Official datasheet for the Diodes Incorporated `PAM8403` filterless Class-D audio power amplifier driving HW-2's wearable speaker for audible `AMBER`/`RED` alert tones, fall-check countdowns, reminder chimes, and TTS voice assistant playback. It details `2.5-5.5 V` supply limits, output power curves into `4 ohm` and `8 ohm` speakers, bridge-tied-load outputs, and thermal protection.

# Key findings

- Outputs up to `3 W` (`4 ohm`) or `~1.5 W` (`8 ohm`) at `5 V` (`~0.8-1.4 W` at `3.6-4.2 V` Li-ion), requiring software PWM amplitude caps (`HW2_AUDIO_MAX_VOLUME`) if paired with miniature `0.5-1 W` transducers.
- Transient current spikes preclude powering `PAM8403` from the ESP32 DevKit's onboard `3.3 V` LDO regulator.
- Because ESP32 hardware DAC pins (`GPIO25/26`) carry `I2C-B`, `GPIO27` drives `PAM8403` via `312.5 kHz` 8-bit LEDC PWM through an RC low-pass network.

# Relevance to HW-2

Directly informs HW-2's audio hardware safety rules in [HARDWARE_AUDIT.md](file:///c:/Users/moham/Desktop/starforge/docs/hardware/HARDWARE_AUDIT.md) (§5-§6: dedicated 5 V / battery rail routing, RC filter on `GPIO27`, software volume clamping) ensuring reliable local audible alarms during network-disconnected emergencies without brownout resets.

# Limitations

8-bit LEDC PWM input limits dynamic SNR (~48 dB theoretical) compared with 16-bit I2S codecs, making it well suited for crisp alarm tones and intelligible 16 kHz speech (`u8_16k`) rather than wide-band audio.
