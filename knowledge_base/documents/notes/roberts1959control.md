---
source_id: roberts1959control
title: "Control Chart Tests Based on Geometric Moving Averages"
authors: ["Roberts SW"]
year: 1959
publisher: "Technometrics"
doi: "10.1080/00401706.1959.10489860"
url: "https://doi.org/10.1080/00401706.1959.10489860"
document_type: curated_summary
topics: [sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Roberts formulated the Exponentially Weighted Moving Average (EWMA)—originally termed the geometric moving average—for tracking gradual drift in sequential time series with constant `O(1)` memory per channel. By weighting the newest observation by `alpha` and prior history by `(1 - alpha)`, EWMA provides a tunable first-order discrete low-pass filter whose steady-state variance scales by `alpha / (2 - alpha)`.

# Key findings

- Choosing `alpha = 0.05` reduces white-noise variance by a factor of `0.05 / 1.95 = 0.0256` (~39x variance reduction, effective memory ~20-40 epochs) with two floating-point multiplies.
- Because low-`alpha` EWMA lags abrupt step emergencies, acute alerting should evaluate unsmoothed (or 1 s) robust z-scores while reserving EWMA for slow drift visualization.
- First-order recursive low-pass filtering efficiently tracks slowly varying physical references on resource-constrained embedded processors.

# Relevance to HW-2

Directly informs two mechanisms in `protocol/ALERT_ENGINE_SPEC.md`: (1) §6.3 computes `ewma` with `alpha = 0.05` over robust 60-second epoch medians strictly for multi-day slow trend display (avoiding EWMA inertia on acute `RED` alerts), and (2) §5 estimates local quasi-static gravity `g_est` via a 1st-order low-pass (`tau = 2 s`) on `|a|`.

# Limitations

Applying EWMA to raw uncleaned sensor streams allows spikes to decay exponentially over many steps; HW-2 mitigates this by applying EWMA only to quality-gated (`>= 45/60 GOOD`), outlier-screened 60-second epoch medians.
