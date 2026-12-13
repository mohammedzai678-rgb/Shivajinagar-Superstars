---
source_id: zhang2015troika
title: "TROIKA: A General Framework for Heart Rate Monitoring Using Wrist-Type Photoplethysmographic Signals During Intensive Physical Exercise"
authors: ["Zhang Z", "Pi Z", "Liu B"]
year: 2015
publisher: "IEEE Transactions on Biomedical Engineering"
doi: "10.1109/TBME.2014.2359372"
url: "https://doi.org/10.1109/TBME.2014.2359372"
document_type: curated_summary
topics: [sensor_reliability_signal_processing, heart_rate_monitoring]
verification_status: verified
---
# Summary

Zhang, Pi, and Liu introduced the TROIKA signal-processing framework to address severe motion-artifact corruption in wrist-type photoplethysmographic heart-rate monitoring during intense physical exercise. They showed that arm-swing frequencies directly overlap cardiac pulse rates in the 1-3.5 Hz band and demonstrated how co-located tri-axial accelerometer signals identify and suppress motion-corrupted spectral components.

# Key findings

- Motion artifacts in wrist PPG share the exact 0.5-4.0 Hz passband of human heart rate, rendering simple bandpass filtering ineffective during vigorous movement.
- Co-located tri-axial accelerometry provides an essential independent reference of mechanical motion energy and dominant cadence frequency.
- Enforcing physiological beat-to-beat continuity constraints prevents sudden jumps to high-amplitude motion harmonics.

# Relevance to HW-2

On the ESP32 wearable, running heavy sparse-matrix solvers on red/IR `MAX30102` streams risks hallucinating smoothed heart rates when optical contact degrades. Guided by Zhang et al.'s characterization of cadence locking, HW-2 fuses `MPU6050` dynamic acceleration (`ENMO`) with PPG inter-beat-interval regularity to gate motion-corrupted epochs explicitly as `Quality::MOTION` (`UNRELIABLE`).

# Limitations

Sparse reconstruction algorithms in TROIKA require multi-second sliding windows and dense matrix operations unsuitable for hard-real-time 8 KB task stacks, and green-LED treadmill datasets underrepresent non-periodic astronaut EVA/maintenance hand motions.


bluetooth coonecctions are not working.