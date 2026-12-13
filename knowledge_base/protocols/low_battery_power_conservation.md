---
protocol_id: proto_low_battery
title: "Low-Battery Wearable Power Conservation & Telemetry Preservation Procedure"
authors: ["HW-2 Embedded Systems Team"]
year: 2026
publisher: "HW-2 Operational Protocol Library"
document_type: protocol
topics: [space_medicine_emergency]
approval_status: approved
verification_status: verified
---
# Low-Battery Power Conservation Procedure

1. When wearable battery drops below `20%` (`low_battery` AMBER alert), reduce TFT display timeout and avoid continuous voice/assistant polling so core 1 Hz physiological monitoring and `LittleFS` recording retain maximum runtime.
2. Connect the wearable charger (`5V` regulated USB/dock) at the next scheduled crew rest window; historical readings and any pending outbox events remain preserved across power down in `LittleFS`.
