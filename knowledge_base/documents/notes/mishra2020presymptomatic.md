---
source_id: mishra2020presymptomatic
title: "Pre-symptomatic detection of COVID-19 from smartwatch data"
authors: ["Mishra T", "Wang M", "Metwally AA", "Bogu GK", "Brooks AW", "Bahmani A", "Ariniello A", "Kellogg R", "Mbonu O", "Snyder MP"]
year: 2020
publisher: "Nature Biomedical Engineering"
doi: "10.1038/s41551-020-00640-6"
url: "https://doi.org/10.1038/s41551-020-00640-6"
document_type: curated_summary
topics: [heart_rate_monitoring, monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Mishra et al. developed retrospective and real-time online anomaly-detection algorithms (RHR-Diff and CuSum) operating on smartwatch resting heart rate, step counts, and sleep duration across more than 5,000 participants. By isolating low-activity heart-rate epochs and accumulating sustained positive deviations above each individual's rolling baseline distribution, the algorithms detected autonomic shifts days before self-reported respiratory symptoms.

# Key findings

- Filtering optical heart-rate streams to low-step/resting epochs removes exercise confounding and exposes subtle sustained autonomic elevations.
- Non-parametric center/dispersion estimates paired with cumulative persistence statistics outperform single-sample thresholding against noisy wearable streams.
- Travel, disrupted sleep, and acute psychological workload generate indistinguishable resting-HR elevations, requiring human-in-the-loop contextual review.

# Relevance to HW-2

This work underpins HW-2's combination of non-parametric personal baseline estimation (`median` and `1.4826 * MAD`), temporal persistence timers (`T_amber = 60 s`, `T_red = 20 s`, `T_escalate = 600 s`), EWMA trend smoothing, and outlier-protected baseline updates (`|z| > 3.5` excluded so acute physiological episodes do not corrupt the stored baseline).

# Limitations

Only 32 confirmed COVID-19 cases had dense pre-symptomatic smartwatch coverage, consumer devices differed in proprietary PPG firmware smoothing, and anomaly detection cannot distinguish infection from non-infectious physiological stressors.
