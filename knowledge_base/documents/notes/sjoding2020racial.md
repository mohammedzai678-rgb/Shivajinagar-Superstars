---
source_id: sjoding2020racial
title: "Racial Bias in Pulse Oximetry Measurement"
authors: ["Sjoding MW", "Dickson RP", "Iwashyna TJ", "Gay SE", "Valley TS"]
year: 2020
publisher: "The New England Journal of Medicine"
doi: "10.1056/NEJMc2029240"
url: "https://doi.org/10.1056/NEJMc2029240"
document_type: curated_summary
topics: [spo2_monitoring, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Sjoding et al. analyzed over 48,000 paired clinical pulse oximetry and arterial blood-gas co-oximetry measurements across two independent hospital cohorts to quantify occult hypoxemia (`SaO2 < 88%` when `SpO2` read `92-96%`). Black patients experienced roughly triple the rate of undetected hypoxemia compared with White patients, demonstrating systematic positive bias in red/infrared pulse oximetry across darker skin pigmentation.

# Key findings

- Occult hypoxemia occurred in 11.7% of Black patient pairs versus 3.6% of White patient pairs in the University of Michigan cohort, replicated in the multicenter eICU cohort.
- Melanin optical absorption perturbs the red/IR ratio-of-ratios (`R`), causing uncompensated calibration curves to overestimate arterial oxygen saturation.
- Optical sensor validation protocols must stratify error and signal quality across the full spectrum of human skin pigmentation.

# Relevance to HW-2

This landmark finding mandates two safeguards in HW-2: (1) [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md) requires recording Fitzpatrick skin type I-VI during bench characterization to audit optical bias transparently, and (2) relative personal-baseline drop detection complements fixed safety-net floors while clearly disclosing uncalibrated SpO2 limitations.

# Limitations

Retrospective clinical study using EHR race labels instead of quantitative skin colorimetry and allowing up to a 10-minute window between recorded SpO2 and arterial blood draw, though subsequent prospective lab studies confirmed the melanin effect.
