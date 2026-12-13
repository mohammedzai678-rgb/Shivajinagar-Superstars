---
source_id: taylor2014considerations
title: "Considerations for the measurement of core, skin and mean body temperatures"
authors: ["Taylor NAS", "Tipton MJ", "Kenny GP"]
year: 2014
publisher: "Journal of Thermal Biology"
doi: "10.1016/j.jtherbio.2014.10.006"
url: "https://doi.org/10.1016/j.jtherbio.2014.10.006"
document_type: curated_summary
topics: [thermoregulation, sensor_reliability_signal_processing, monitoring_technologies]
verification_status: verified
---
# Summary

Taylor, Tipton, and Kenny provide a rigorous metrological and physiological review of deep-core, cutaneous, and mean-body temperature measurement. They detail why peripheral skin sites behave as variable heat-exchange shells strongly influenced by ambient airflow, local strap insulation, and vasomotor tone, and establish strict experimental rules for calibrating and mounting contact surface temperature transducers.

# Key findings

- Covering a skin temperature sensor with an insulating wristband traps heat and moisture, elevating local skin temperature relative to uncovered adjacent skin.
- Single-site wrist skin temperature should never be passed through static linear offsets to claim 'estimated core temperature' across exercise or ambient shifts.
- Validating a skin sensor requires co-locating a calibrated reference surface thermistor under matched contact pressure and thermal insulation after full equilibration.

# Relevance to HW-2

Directly informs HW-2's temperature validation method in [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md) (§1-§2: NIST-traceable surface thermistor placed within `15 mm` under matched thermal insulation after `>= 180 s` equilibration) and forbids firmware/backend conversion of `MAX30205` skin data into fabricated 'core temperature' numbers.

# Limitations

Does not model microgravity boundary-layer stagnation or spacesuit Liquid Cooling and Ventilation Garment (LCVG) tubing effects that further decouple wrist skin temperature from core thermal state.
