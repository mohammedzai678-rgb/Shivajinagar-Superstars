---
source_id: perhonen2001cardiac
title: "Cardiac atrophy after bed rest and spaceflight"
authors: ["Perhonen MA", "Franco F", "Lane LD", "Buckey JC", "Blomqvist CG", "Zerwekh JE", "Peshock RM", "Weatherall PT", "Levine BD"]
year: 2001
publisher: "Journal of Applied Physiology"
doi: "10.1152/jappl.2001.91.2.645"
url: "https://doi.org/10.1152/jappl.2001.91.2.645"
document_type: curated_summary
topics: [microgravity_cardiovascular_adaptation, spaceflight_cardiovascular]
verification_status: verified
---
# Summary

Perhonen et al. used cine magnetic resonance imaging to quantify left ventricular mass and chamber remodeling during prolonged sedentary bed rest (up to 12 weeks) and 10-day human spaceflight. Both microgravity and bed-rest unloading induced rapid, non-pathological reductions in left ventricular mass and mean wall thickness alongside smaller end-diastolic volumes, directly contributing to diminished post-flight stroke volume and compensatory elevations in submaximal and upright heart rate.

# Key findings

- Left ventricular mass decreased by ~9.1% after a 10-day orbital flight without heavy exercise countermeasures and by 8-15.6% over 6-12 weeks of bed rest.
- Reduced cardiac chamber compliance and lower filling volumes shift the Frank-Starling operating point, requiring higher heart rates for equivalent workloads.
- Structural remodeling represents adaptive plasticity to chronic preload/afterload unloading and motivates vigorous in-flight aerobic and resistive exercise.

# Relevance to HW-2

Progressive cardiac remodeling explains why an astronaut's resting and exercise heart-rate distributions drift gradually over multi-week missions if exercise volume changes. HW-2 captures these slow physiological shifts via nightly personal baseline recomputation, EWMA trend tracking (`alpha = 0.05`), and medical-officer version approval whenever `|delta_center| > 1.0 scale`.

# Limitations

The spaceflight imaging cohort comprised only four male crewmembers on a 10-day Shuttle mission lacking modern ISS treadmill and cycle ergometer workloads, which subsequent studies showed can largely prevent ventricular mass loss.
