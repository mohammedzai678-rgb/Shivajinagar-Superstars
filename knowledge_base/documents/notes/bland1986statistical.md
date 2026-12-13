---
source_id: bland1986statistical
title: "Statistical methods for assessing agreement between two methods of clinical measurement"
authors: ["Bland JM", "Altman DG"]
year: 1986
publisher: "The Lancet"
doi: "10.1016/S0140-6736(86)90837-8"
url: "https://doi.org/10.1016/S0140-6736(86)90837-8"
document_type: curated_summary
topics: [sensor_reliability_signal_processing, monitoring_technologies]
verification_status: verified
---
# Summary

Bland and Altman established the canonical statistical methodology for evaluating agreement between a candidate physiological instrument and an established reference sensor. Using pulse-oximetry and peak-flow examples, they proved why high correlation coefficients mislead engineers when comparing two instruments measuring the same quantity, replacing correlation claims with paired Mean Bias and 95% Limits of Agreement (`Bias +/- 1.96 * s_d`) plotted against the pairwise mean.

# Key findings

- High Pearson correlation (`r`) reflects shared dynamic range across subjects rather than small pairwise measurement error.
- Plotting `(y_i - x_i)` against `(y_i + x_i)/2` immediately exposes fixed calibration offsets, saturation nonlinearity, and amplitude-dependent scatter.
- Acceptable agreement is an engineering/physiological judgment on the width of the 95% Limits of Agreement, never a hypothesis-test p-value.

# Relevance to HW-2

Forms the core statistical backbone of [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md) (§4) and `tests/validation/evaluate_accuracy.py`, requiring every HW-2 bench comparison (`MAX30102` HR/SpO2 and `MAX30205` skin temp vs reference instruments) to report Mean Bias, MAE, RMSE, and 95% Bland-Altman LoA alongside quality-exclusion yield.

# Limitations

Naive pooling of autocorrelated 1 Hz samples across multiple wearers underestimates `s_d` unless corrected for repeated measures per participant or evaluated on synchronized window averages.
