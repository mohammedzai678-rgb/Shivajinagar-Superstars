---
source_id: bourke2007evaluation
title: "Evaluation of a threshold-based tri-axial accelerometer fall detection algorithm"
authors: ["Bourke AK", "O'Brien JV", "Lyons GM"]
year: 2007
publisher: "Gait & Posture"
doi: "10.1016/j.gaitpost.2006.09.012"
url: "https://doi.org/10.1016/j.gaitpost.2006.09.012"
document_type: curated_summary
topics: [activity_exercise, space_medicine_emergency, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Bourke, O'Brien, and Lyons benchmarked vector-magnitude threshold algorithms on tri-axial accelerometers across 240 simulated falls and 240 activities of daily living. They demonstrated that while resultant acceleration peaks around `2.7-3.5 g` reliably detect sudden impacts, impact peaks alone overlap energetic everyday movements, making multi-stage post-impact verification essential for usable false-alarm rates.

# Key findings

- Orientation-independent resultant acceleration magnitude `|a|` detects sudden impacts across all fall directions without requiring pre-known sensor orientation.
- An impact peak (`>= 3.0 g`) by itself produces unacceptably high false positives, especially on a moving limb.
- Requiring sustained post-impact stillness separates incapacitating falls or collisions from vigorous normal activity.

# Relevance to HW-2

Directly justifies HW-2's three-barrier `fall_suspected` logic in `protocol/ALERT_ENGINE_SPEC.md` §5: (1) an impact (`|a| >= 3.0 g`) alone raises **no** alert; (2) it must be followed within `2 s` by continuous stillness (`a_dyn < 30 mg` AND `gyro < 10 dps`) for `>= 20 s`; and (3) the watch displays an interactive 30-second `'ARE YOU OK?'` cancellation countdown before escalating to `RED`.

# Limitations

In orbital `0 g`, astronauts do not 'fall' to a floor under gravity, though high-g module impacts followed by unconsciousness/immobility follow the exact same `impact -> sustained stillness -> unacknowledged prompt` signature; partial-g (Moon/Mars) and ground ops preserve gravitational falls.
