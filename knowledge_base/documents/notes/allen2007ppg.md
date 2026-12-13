---
source_id: allen2007ppg
title: "Photoplethysmography and its application in clinical physiological measurement"
authors: ["Allen J"]
year: 2007
publisher: "Physiological Measurement"
doi: "10.1088/0967-3334/28/3/R01"
url: "https://doi.org/10.1088/0967-3334/28/3/R01"
document_type: curated_summary
topics: [heart_rate_monitoring, spo2_monitoring, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Allen provides the authoritative physics and instrumentation review of photoplethysmography (PPG). The paper details optical tissue interaction across red and near-infrared wavelengths, separation of the cardiac-synchronous pulsatile (`AC`) waveform from respiratory, sympathetic, and thermoregulatory slow baseline (`DC`) components, differences between transmittance and reflectance geometries, and key physical artifact mechanisms.

# Key findings

- Pulsatile arterial blood volume modulation (`AC`) typically represents well under 2% of total backscattered `DC` intensity, making PPG inherently vulnerable to mechanical displacement.
- Cold vasoconstriction and excessive strap pressure collapse local dermal pulsatility, driving perfusion index (`AC/DC`) into the noise floor.
- Ambient optical leakage and venous sloshing during limb motion corrupt both peak-interval HR detection and dual-wavelength ratio-of-ratios calculations.

# Relevance to HW-2

Allen's PPG physics directly governs HW-2's firmware signal-quality state machine on the `MAX30102`: low `DC` return flags `NO_CONTACT`, ADC rail clipping flags `SATURATED`, collapsed `AC/DC` perfusion index flags `LOW_PERFUSION`, and any non-`GOOD` quality forces `UNRELIABLE` so corrupted optical noise never generates false `GREEN` reassurance or spurious vital alarms.

# Limitations

Primarily examines clinical stationary probes under controlled room lighting; wearable wrist reflectance setups suffer roughly an order-of-magnitude lower perfusion modulation than the finger-pad measurements emphasized in this review.
