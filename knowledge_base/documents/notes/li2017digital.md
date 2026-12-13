---
source_id: li2017digital
title: "Digital Health: Tracking Physiomes and Activity Using Wearable Biosensors Reveals Useful Health-Related Information"
authors: ["Li X", "Dunn J", "Salins D", "Zhou G", "Zhou W", "Schussler-Fiorenza Rose SM", "Perelman D", "Colbert E", "Gutierrez R", "Sutton S", "Rego S", "Wu R", "Luo K", "Lee H", "Snyder MP"]
year: 2017
publisher: "PLoS Biology"
doi: "10.1371/journal.pbio.2001402"
url: "https://doi.org/10.1371/journal.pbio.2001402"
document_type: curated_summary
topics: [monitoring_technologies, heart_rate_monitoring, thermoregulation, spo2_monitoring]
verification_status: verified
---
# Summary

Li et al. demonstrated that continuous wearable biosensing of heart rate, wrist skin temperature, physical activity, and capillary SpO2 captures individualized 'physiomes' capable of flagging physiological stress and early illness. By learning each wearer's normal resting and activity-adjusted distributions over weeks to months, their personal-deviation algorithm detected presymptomatic infection-related resting tachycardia and skin warming as well as high-altitude cabin SpO2 desaturation.

# Key findings

- Intra-individual resting heart rate and wrist skin temperature have much narrower variance than population norms, making personal z-score deviations far more sensitive than static cut-offs.
- Simultaneous elevation of resting heart rate and wrist skin temperature preceded symptomatic inflammatory episodes.
- Conditioning physiological baselines on accelerometer-derived activity classes is indispensable to avoid false alarms from routine movement.

# Relevance to HW-2

Li et al. provide direct methodological justification for three core pillars of `protocol/ALERT_ENGINE_SPEC.md`: (1) activity-grouped personal baselines (`rest`, `light`, `active`), (2) multi-sensor agreement (`k = 0.5` persistence acceleration when two or more metrics simultaneously exceed `AMBER` candidates), and (3) personalized wrist skin-temperature deviation tracking.

# Limitations

Elevated resting heart rate and skin temperature are non-specific physiological stress markers affected by dehydration, poor sleep, alcohol, or ambient temperature, so wearable alerts serve as investigative cues rather than medical diagnoses.
