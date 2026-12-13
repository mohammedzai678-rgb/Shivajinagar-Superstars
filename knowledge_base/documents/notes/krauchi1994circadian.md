---
source_id: krauchi1994circadian
title: "Circadian rhythm of heat production, heart rate, and skin and core temperature under unmasking conditions in men"
authors: ["Krauchi K", "Wirz-Justice A"]
year: 1994
publisher: "American Journal of Physiology-Regulatory, Integrative and Comparative Physiology"
doi: "10.1152/ajpregu.1994.267.3.R819"
url: "https://doi.org/10.1152/ajpregu.1994.267.3.R819"
document_type: curated_summary
topics: [thermoregulation, sleep_circadian]
verification_status: verified
---
# Summary

Krauchi and Wirz-Justice isolated the endogenous circadian coupling between heat production, heart rate, core rectal temperature, proximal skin temperature, and distal extremity (hand/wrist/foot) skin temperature under constant-routine protocols. Crucially, they demonstrated that distal extremity skin temperature moves *inversely* to core temperature across the circadian cycle: peripheral vasodilation warms the wrist in the evening precisely to shed core heat before sleep.

# Key findings

- Distal extremity skin temperature (wrist/hand) rises by `1-3 degC` prior to sleep onset via sympathetic withdrawal and vasodilation while core temperature falls.
- Acute sympathetic activation or stress triggers distal vasoconstriction, causing wrist skin temperature to *drop* even if core temperature rises.
- Normal wrist skin temperature exhibits natural diurnal standard deviations far exceeding core temperature's tight `~0.2-0.4 degC` band.

# Relevance to HW-2

Proves why applying a clinical core-temperature threshold (e.g., `37.5 degC` oral fever or `35.0 degC` core hypothermia) to HW-2's wrist `MAX30205` would be physiologically invalid. HW-2 therefore uses **two-sided** personal wrist-skin z-scores (`scale_floor = 0.20 degC`), sets conservative skin safety-net ceilings (`37.5 degC` amber, `39.0 degC` red), and labels every datum `skin temperature, not core`.

# Limitations

Controlled `22 degC` supine laboratory room eliminates sleeve insulation changes, cabin fan drafts, and exercise sweat cooling that add further variance to free-living wrist skin measurements.
