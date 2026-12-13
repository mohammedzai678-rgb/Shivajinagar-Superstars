---
source_id: mannini2010machine
title: "Machine Learning Methods for Classifying Human Physical Activity from On-Body Accelerometers"
authors: ["Mannini A", "Sabatini AM"]
year: 2010
publisher: "Sensors"
doi: "10.3390/s100201154"
url: "https://doi.org/10.3390/s100201154"
document_type: curated_summary
topics: [activity_exercise, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Mannini and Sabatini systematically evaluate feature extraction, gravity-versus-motion signal separation, window sizing, and classification methods for wearable tri-axial accelerometers. Crucially, they analyze how low-pass filtering isolates the slowly varying gravitational baseline from dynamic movement acceleration and compare short sliding windows (1-4 s) across ambulatory and stationary human postures.

# Key findings

- Separating slowly varying static acceleration (`< 0.3-0.5 Hz`) from dynamic movement energy enables posture-independent intensity estimation.
- Two-second evaluation windows balance crisp state-transition latency against feature variance.
- Posture classifiers relying on static pitch/roll gravity projections break down when sensor orientation or gravitational environment changes.

# Relevance to HW-2

Motivated HW-2's deterministic, microgravity-safe activity pipeline in `protocol/ALERT_ENGINE_SPEC.md` §5: instead of a brittle 1 g posture classifier, HW-2 uses a 2-second window over gravity-subtracted dynamic acceleration (`a_dyn = ||a| - g_est|`, `tau = 2 s`) paired with gyroscope angular rate (`< 20 dps` for `REST`), evaluated via 4x4 confusion matrices and Cohen's kappa.

# Limitations

Complex Hidden Markov Model and SVM classifiers benchmarked in the paper assume terrestrial gait kinematics (walking, stairs) that do not exist in weightlessness, reinforcing HW-2's choice of transparent physical-intensity buckets (`REST`/`LIGHT`/`MODERATE`/`VIGOROUS`).
