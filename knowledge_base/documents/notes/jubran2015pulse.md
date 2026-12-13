---
source_id: jubran2015pulse
title: "Pulse oximetry"
authors: ["Jubran A"]
year: 2015
publisher: "Critical Care"
doi: "10.1186/s13054-015-0984-8"
url: "https://doi.org/10.1186/s13054-015-0984-8"
document_type: curated_summary
topics: [spo2_monitoring, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Jubran reviews the spectrophotometric principles, calibration foundations, accuracy limits, and physiological pitfalls of two-wavelength pulse oximetry. By comparing normalized pulsatile absorbance at red (~660 nm) and infrared (~880-940 nm) wavelengths against empirical volunteer desaturation curves, pulse oximeters track changes in oxygenation non-invasively but remain bounded by calibration dispersion, dyshemoglobin blindness, venous pulsations, vasoconstriction, and skin pigmentation.

# Key findings

- Beer-Lambert scattering deviations in living tissue require every pulse oximeter probe geometry to be empirically calibrated against arterial blood-gas co-oximetry.
- Dyshemoglobins (COHb from cabin fire/smoke, MetHb) absorb at 660 nm and falsely elevate two-wavelength SpO2 readings despite tissue hypoxia.
- Low perfusion, vasoconstriction, venous congestion, and motion artifacts produce rapid, non-physiological SpO2 dips that require waveform-quality gating and persistence checks.

# Relevance to HW-2

Jubran provides critical guardrails for HW-2: (1) SpO2 deviations are evaluated strictly `low-only` (`d = max(0, -z)`) with `scale_floor = 1.0%` and `T_amber = 60 s` / `T_red = 20 s` persistence to reject transient motion dips; (2) packets explicitly carry `calibrated: false`; and (3) RAG responses warn that cabin smoke/CO exposure cannot be ruled out by normal two-LED SpO2.

# Limitations

Synthesizes ICU transmittance and forehead reflectance monitors with proprietary clinical calibration curves; bare `MAX30102` breakouts lack probe-specific human desaturation calibration.
