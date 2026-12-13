---
source_id: flynnevans2016circadian
title: "Circadian misalignment affects sleep and medication use before and during spaceflight"
authors: ["Flynn-Evans EE", "Barger LK", "Kubey AA", "Sullivan JP", "Czeisler CA"]
year: 2016
publisher: "npj Microgravity"
doi: "10.1038/npjmgrav.2015.19"
url: "https://doi.org/10.1038/npjmgrav.2015.19"
document_type: curated_summary
topics: [sleep_circadian, thermoregulation, long_duration_spaceflight]
verification_status: verified
---
# Summary

Flynn-Evans et al. tracked circadian alignment in 21 astronauts across 3,248 days aboard the ISS using continuous wrist actigraphy and peripheral skin-temperature sensors. Absence of Earth's natural 24-hour solar light-dark cues (replaced by 90-minute orbital sunrises and dim artificial cabin lighting) plus operational schedule slams left astronauts circadianly misaligned on nearly one-fifth of flight days, degrading sleep quality and cognitive readiness.

# Key findings

- Circadian misalignment occurred on ~19% of ISS flight days and was strongly associated with shortened sleep and higher sleep-aid consumption.
- Continuous peripheral skin temperature paired with wrist motion successfully tracked endogenous circadian phase non-invasively in microgravity.
- Operational 'slam shifts' for visiting spacecraft dockings and EVAs alter diurnal heart-rate and skin-temperature timing.

# Relevance to HW-2

Validates the aerospace utility of HW-2's combined wrist skin-temperature (`MAX30205`) and wrist inertial (`MPU6050`) sensor suite for longitudinal rest/circadian trend summaries (`SeriesSummary` in `ai/interfaces.py`), schedule-aware reminder timing, and grounded RAG counseling on circadian hygiene during orbital operations.

# Limitations

Raw wrist skin temperature is masked by physical activity and ambient convection, requiring HW-2's `resting_summary` (`q == GOOD` restricted to `activity == REST`) when inspecting resting thermal or cardiovascular trends.
