---
source_id: barger2014prevalence
title: "Prevalence of sleep deficiency and use of hypnotic drugs in astronauts before, during, and after spaceflight: an observational study"
authors: ["Barger LK", "Flynn-Evans EE", "Kubey A", "Walsh L", "Ronda JM", "Wang W", "Wright KP Jr", "Czeisler CA"]
year: 2014
publisher: "The Lancet Neurology"
doi: "10.1016/S1474-4422(14)70122-X"
url: "https://doi.org/10.1016/S1474-4422(14)70122-X"
document_type: curated_summary
topics: [sleep_circadian, long_duration_spaceflight, activity_exercise]
verification_status: verified
---
# Summary

Barger et al. conducted the largest prospective study of astronaut sleep, collecting over 4,300 nights of wrist actigraphy and daily diaries across 64 Space Shuttle and 21 ISS crewmembers before, during, and after spaceflight. Chronic sleep curtailment (~6.0 hours/night) and widespread hypnotic medication use (~75% of crew) prevailed across both short and long missions, creating operational fatigue and emergency-wakefulness risks.

# Key findings

- Astronauts averaged ~6.09 hours of actigraphy-estimated sleep per 24 hours on ISS missions, far below NASA's 8.5-hour scheduled allocation.
- Three-quarters of astronauts used hypnotic medications in orbit, raising safety concerns if an emergency alarm requires rapid cognitive arousal mid-sleep.
- Continuous wrist actigraphy is operationally well tolerated by astronauts over multi-month increments.

# Relevance to HW-2

Informs three operational aspects of HW-2: (1) `inactivity` AMBER prompts (`>= 30 min` stillness) explicitly suppress themselves during scheduled sleep windows (`ALERT_ENGINE_SPEC.md` §5) to avoid worsening astronaut sleep fragmentation; (2) `RED` emergency alarms drive `PAM8403` audio tones capable of waking sleeping crew; and (3) sleep/medication `reminders` and RAG context reflect real ISS sleep deficits.

# Limitations

Tri-axial wrist actigraphy measures motor stillness rather than cortical EEG sleep stages, so HW-2 treats scheduled sleep windows and prolonged `REST` bouts as rest/sleep-opportunity indicators rather than clinical polysomnography.
