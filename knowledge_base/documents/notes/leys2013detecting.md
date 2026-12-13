---
source_id: leys2013detecting
title: "Detecting outliers: Do not use standard deviation around the mean, use absolute deviation around the median"
authors: ["Leys C", "Ley C", "Klein O", "Bernard P", "Licata L"]
year: 2013
publisher: "Journal of Experimental Social Psychology"
doi: "10.1016/j.jesp.2013.03.013"
url: "https://doi.org/10.1016/j.jesp.2013.03.013"
document_type: curated_summary
topics: [sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Leys et al. critique the widespread misuse of `mean +/- k * SD` rules for anomaly and outlier detection in noisy empirical data. Because extreme observations quadratically inflate sample variance, corrupted samples conceal themselves behind an artificially widened standard deviation. Replacing mean and SD with the sample median and Gaussian-consistent Median Absolute Deviation (`1.4826 * MAD`) yields a 50% breakdown estimator immune to up to half of a sample window being contaminated.

# Key findings

- Mean/SD anomaly thresholds suffer severe masking whenever transient motion spikes or physiological excursions enter the estimation sample.
- Scaling `MAD` by `1 / Phi^-1(0.75) = 1.4826` makes it asymptotically equivalent to `1 sigma` under normal noise while preserving 50% breakdown robustness.
- Robust deviation rules perform reliably even on small initial sample sizes (`n = 30` provisional epochs).

# Relevance to HW-2

Directly justifies the personal baseline and alert score equations in `protocol/ALERT_ENGINE_SPEC.md` (§2-§3, §6.3): `center = median`, `scale = 1.4826 * MAD`, and `s = max(baseline.scale, scale_floor)` (`3.0 bpm`, `1.0%`, `0.20 degC`), where `scale_floor` explicitly prevents MAD implosion on quantized integer `SpO2` or steady resting vitals.

# Limitations

Symmetric two-sided `MAD` does not capture natural physiological skewness (e.g., ceiling compression of `SpO2` near 99-100%), which HW-2 addresses by configuring `SpO2` deviations as strictly `low-only`.
