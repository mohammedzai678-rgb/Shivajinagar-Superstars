---
source_id: bent2020investigating
title: "Investigating sources of inaccuracy in wearable optical heart rate sensors"
authors: ["Bent B", "Goldstein BA", "Kibbe WA", "Dunn JP"]
year: 2020
publisher: "npj Digital Medicine"
doi: "10.1038/s41746-020-0226-6"
url: "https://doi.org/10.1038/s41746-020-0226-6"
document_type: curated_summary
topics: [heart_rate_monitoring, monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Bent et al. benchmarked six consumer and research-grade wrist photoplethysmography devices against reference electrocardiogram recordings in 53 participants deliberately balanced across Fitzpatrick skin types I through VI during seated rest, paced breathing, walking, and keyboard typing. Motion and activity type dominated optical heart-rate error and missing-data rates, including rhythmic typing artifacts that mimic wrist motion without whole-body locomotion.

# Key findings

- Wrist PPG mean absolute error rises sharply by ~30% or more during walking and typing compared with quiet seated rest.
- Subtle repetitive finger/tendon movements (such as typing) corrupt wrist PPG waveforms even when gross locomotion appears low.
- Validation studies must report missing/dropped sample rates alongside MAE and Bland-Altman error across diverse skin tones and scripted motion tasks.

# Relevance to HW-2

Bent et al. directly shaped HW-2's [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md): Condition C2 tests typing and paced wrist flexion specifically for tendon-motion PPG corruption, Fitzpatrick I-VI skin tone is recorded, and Signal-Quality Exclusion Rate (`UNRELIABLE` yield loss) must be reported separately from `GOOD`-filtered MAE/RMSE.

# Limitations

Evaluated commercial green-LED wrist trackers rather than bare red/infrared `MAX30102` reflectance hardware, which exhibits deeper tissue penetration and higher sensitivity to motion artifacts than green-wavelength PPG.
