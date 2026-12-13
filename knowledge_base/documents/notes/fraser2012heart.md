---
source_id: fraser2012heart
title: "Heart rate and daily physical activity with long-duration habitation of the International Space Station"
authors: ["Fraser KS", "Greaves DK", "Shoemaker JK", "Blaber AP", "Hughson RL"]
year: 2012
publisher: "Aviation, Space, and Environmental Medicine"
doi: "10.3357/asem.3206.2012"
url: "https://doi.org/10.3357/asem.3206.2012"
document_type: curated_summary
topics: [heart_rate_monitoring, activity_exercise, long_duration_spaceflight]
verification_status: verified
---
# Summary

Fraser et al. combined 24-hour ambulatory electrocardiogram monitoring with multi-site actigraphy in astronauts before, during, and after long-duration ISS missions to characterize how weightlessness alters daily heart-rate and physical-activity distributions. Because microgravity eliminates upright postural muscle work and hydrostatic venous pooling during routine cabin tasks, non-exercise daytime heart rate decreased relative to terrestrial ambulation, punctuated only by deliberate exercise sessions.

# Key findings

- Routine non-exercise ISS work requires substantially lower cardiovascular effort than 1 g ambulation, shifting daytime baseline heart rate downward in flight.
- High heart-rate excursions in orbit correspond tightly to scheduled aerobic/resistive exercise bouts captured by concurrent accelerometry.
- Coupling continuous motion sensing with heart-rate telemetry is essential to prevent misclassifying exercise tachycardia or microgravity unloading shifts.

# Relevance to HW-2

Fraser et al. directly motivate HW-2's pairing of `MAX30102` heart rate with `MPU6050` dynamic accelerometry (`ENMO`). Evaluating heart-rate z-scores against activity-matched personal baseline buckets (`rest`, `light`, `active`) prevents normal countermeasure exercise from triggering false tachycardia alarms while maintaining sensitivity during genuine `REST` epochs.

# Limitations

Data came from periodic 24-hour Holter/actigraphy sessions in fewer than ten ISS crewmembers, and limb accelerometers cannot directly quantify isometric resistive force during ARED workouts without external load logs.
