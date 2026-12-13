---
source_id: vanhees2013separating
title: "Separating Movement and Gravity Components in an Acceleration Signal and Implications for the Assessment of Human Daily Physical Activity"
authors: ["van Hees VT", "Gorzelniak L", "Dean Leon EC", "Eder M", "Pias M", "Taherian S", "Ekelund U", "Renstrom F", "Franks PW", "Horsch A", "Brage S"]
year: 2013
publisher: "PLoS ONE"
doi: "10.1371/journal.pone.0061691"
url: "https://doi.org/10.1371/journal.pone.0061691"
document_type: curated_summary
topics: [activity_exercise, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

van Hees et al. systematically compared mathematical methods for separating dynamic human body movement from the static gravitational component in raw wrist tri-axial accelerometry, introducing and validating the widely used `ENMO` (Euclidean Norm Minus One) metric in `mg` units across large human free-living and calibrated laboratory cohorts.

# Key findings

- Computing vector magnitude `|a|` prior to static-gravity subtraction eliminates cross-axis projection errors during slow wrist rotation.
- Expressing dynamic wrist acceleration in `mg` (`< 30 mg` sedentary rest, `30-100 mg` light, `100-300 mg` moderate, `>= 300 mg` vigorous) provides intuitive, sensor-agnostic physical thresholds.
- Fixed `1.0 g` subtraction depends on Earth's gravitational field and sensor gain calibration.

# Relevance to HW-2

Directly inspired HW-2's gravity-adaptive ENMO generalization in `protocol/ALERT_ENGINE_SPEC.md` §5: replacing fixed `1 g` with a 1st-order low-pass estimate `g_est` (`tau = 2 s`) of `|a|` (`a_dyn = ||a| - g_est|`) automatically cancels sensor scale bias on Earth (`g_est -> 1 g`) AND remains seamlessly valid in orbital microgravity (`g_est -> 0 g`, `a_dyn -> |a|`), Moon, or Mars.

# Limitations

During sustained constant-radius centrifugation or multi-second uniform linear acceleration (launch/re-entry), a `tau = 2 s` low-pass absorbs steady g-loads into `g_est`, isolating local limb motion relative to the vehicle frame.
