---
source_id: invensense_mpu6050
title: "MPU-6000 and MPU-6050 Product Specification (Revision 3.4, PS-MPU-6000A-00)"
authors: ["TDK InvenSense"]
year: 2013
publisher: "TDK InvenSense"
doi: null
url: "https://invensense.tdk.com/products/motion-tracking/6-axis/mpu-6050/"
document_type: curated_summary
topics: [activity_exercise, monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Official product specification for the TDK InvenSense `MPU-6050` 6-axis MEMS inertial measurement unit deployed on HW-2 I2C Bus B. It defines full-scale accelerometer (`+/- 2 g` to `+/- 16 g`) and gyroscope (`+/- 250` to `+/- 2000 dps`) ranges, 16-bit sensitivity scale factors, programmable digital low-pass filter bandwidths, `AD0` address selection (`0x69` vs `0x68`), and `WHO_AM_I` behavior.

# Key findings

- Tying `AD0 = 3.3 V` shifts the I2C bus address to `0x69` to avoid colliding with the `DS3231` RTC (`0x68`), while register `WHO_AM_I (0x75)` still reads `0x68`.
- Choosing `+/- 8 g` accelerometer range (`4096 LSB/g`) prevents clipping above the `3.0 g` impact threshold (`ALERT_ENGINE_SPEC.md` §5) while retaining `< 0.25 mg/LSB` resolution for `30 mg` `REST` ENMO detection.
- Uncalibrated gyro zero-rate offset (`+/- 20 dps` factory spec) requires boot/stillness bias calibration for accurate `< 10-20 dps` stillness gating.

# Relevance to HW-2

Directly underpins HW-2's bus resolution (`MPU6050@0x69` on `Wire1`), `WHO_AM_I == 0x68` health verification, `ENMO` 4-class activity classification, PPG motion-artifact gating, two-stage `>= 3.0 g` impact + stillness fall prompt, and microgravity `orientation_ref = 'none'` fallback documented in [HARDWARE_AUDIT.md](file:///c:/Users/moham/Desktop/starforge/docs/hardware/HARDWARE_AUDIT.md).

# Limitations

Lacks an integrated magnetometer; without a 1 g gravity vector in orbit, absolute 3D attitude drifts over minutes due to MEMS gyroscope bias instability and thermal drift.
