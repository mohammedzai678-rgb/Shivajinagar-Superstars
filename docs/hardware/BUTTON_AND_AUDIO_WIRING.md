# Button and audio wiring

This guide matches the ESP32 DevKit V1 / ESP32-WROOM-32 firmware pin map.

## One-button start

The onboard **BOOT** button is GPIO0. Firmware starts its RTOS services and BLE
advertising when the board powers on. After boot, a short tap on BOOT starts
sensor monitoring; holding BOOT starts push-to-talk, and releasing it ends the
voice request. Do not hold BOOT while resetting or powering on the board because
GPIO0 selects the ESP32 download mode.

For an external button, connect a momentary normally-open switch between **GPIO0**
and **GND**. The firmware enables the internal pull-up. GPIO13 is already reserved
for the SOS button and should not be reused.

The dashboard's **Start + connect ESP32** button opens the browser's ESP32 picker
the first time, then connects to its BLE data service and requests monitoring.
Previously permitted ESP32 devices can reconnect with one click. Firmware and
dashboard startup still require the computer's local stack to be running.

## Piezo alerts and voice output

### Passive piezo buzzer — GPIO27

- Piezo `+` → **GPIO27**; piezo `−` → **GND**.
- The SOS, reminder, and dashboard-message tones use a 2.4 kHz square wave on
  GPIO27. This direct connection is for a passive piezo only.
- A magnetic buzzer or 4/8 Ω speaker must not be connected directly to a GPIO.

### Voice speaker — GPIO27 and PAM8403

- GPIO27 PWM → the RC low-pass and coupling stage → PAM8403 **L-IN**; share signal
  ground. Use the filter stage specified for this PWM output in the hardware
  design.
- Power the PAM8403 from a regulated 5 V supply, not the ESP32 3.3 V pin.
- Connect one passive speaker across **LOUT+** and **LOUT−**. PAM8403 outputs are
  bridge-tied: do not connect either speaker terminal to GND.
- Use a speaker matched to the amplifier and set a safe volume. Do not connect
  earphones directly to GPIO27 or to the PAM8403 speaker outputs.

The piezo alerts and amplified voice output share GPIO27 at different times. The
microphone input remains the INMP441: BCLK/SCK → GPIO14, WS/LRCL → GPIO16,
SD/DOUT → GPIO34, plus 3.3 V and GND.

## Phone earphones over Bluetooth

The dashboard data connection is BLE GATT. The current firmware uses NimBLE and
does not implement Bluetooth Classic audio (A2DP/HFP), so it cannot currently
pair the earphones as an audio headset. GPIO wiring cannot add that audio profile.
Using the earphones themselves for playback and microphone requires replacing the
BLE-only host with a dual-mode Bluetooth audio implementation and validating it
with the specific headset. Until then, use the GPIO27 piezo and amplifier paths
described above.

See [HARDWARE_AUDIT.md](HARDWARE_AUDIT.md) for the complete pin map and audio
amplifier checks.
