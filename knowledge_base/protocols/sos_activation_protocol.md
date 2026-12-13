---
protocol_id: proto_sos_activation
title: "Emergency SOS Activation, Countdown & Mission Control Escalation Protocol"
authors: ["HW-2 Flight Operations Engineering"]
year: 2026
publisher: "HW-2 Operational Protocol Library"
document_type: protocol
topics: [space_medicine_emergency]
approval_status: approved
verification_status: verified
---
# Emergency SOS Activation Protocol

1. **Immediate Activation:** Press and hold the physical SOS button (`GPIO13`) or the touchscreen **SOS** control for **3 seconds** to arm the emergency sequence.
2. **Countdown & Accidental-Trigger Cancellation:** A visible **5-second countdown** appears on the TFT display. Tap **CANCEL** during those 5 seconds if triggered accidentally.
3. **Offline Persistence & Retry:** Once the countdown reaches zero, an immutable `SOS-...` event ID is written to `LittleFS` with your latest HR, SpO2, wrist skin temperature, motion state, and UTC timestamp, and retransmitted every **5 seconds** until Mission Control's server acknowledges receipt (`down/ack`).
4. **Post-Transmission Cancellation Policy:** Requesting cancellation after transmission marks the event `cancel_requested` on Mission Control's console; it **never** silently closes the emergency until an authorized Flight Controller / Flight Surgeon verifies crew safety and enters a mandatory resolution note.
