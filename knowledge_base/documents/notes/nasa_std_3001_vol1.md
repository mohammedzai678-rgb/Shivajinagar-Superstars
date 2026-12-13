---
source_id: nasa_std_3001_vol1
title: "NASA-STD-3001, Volume 1, Revision C: NASA Space Flight Human-System Standard, Volume 1: Crew Health"
authors: ["NASA Office of the Chief Health and Medical Officer"]
year: 2023
publisher: "National Aeronautics and Space Administration"
doi: null
url: "https://www.nasa.gov/ochmo/health-operations-and-oversight/hms-standards/"
document_type: curated_summary
topics: [space_medicine_emergency, long_duration_spaceflight, activity_exercise, radiation_health]
verification_status: verified
---
# Summary

`NASA-STD-3001 Volume 1 (Revision C, 2023)` is NASA's authoritative human-system technical standard governing crew health across low Earth orbit, lunar Artemis, and deep-space exploration programs. Issued by the Office of the Chief Health and Medical Officer, it specifies Levels of Medical Care (I through V), in-flight physiological monitoring, emergency response capabilities, exercise and nutritional countermeasures, circadian/fatigue protection, and radiation exposure limits.

# Key findings

- As missions progress from LEO (`Level of Care III/IV`) to lunar/Mars exploration (`Level of Care V`), medical systems must operate autonomously without real-time ground return.
- Crew health architectures must support role-governed medical officer review, caution-and-warning prioritization, and protected uninterrupted sleep allocations.
- Continuous countermeasure adherence (exercise, hydration, nutrition, circadian alignment) is treated as a primary preventive medical requirement.

# Relevance to HW-2

Maps directly onto HW-2's system architecture: tiered `GREEN` / `AMBER` (caution) / `RED` (warning) / `UNRELIABLE` (fault) annunciation, dedicated hardware `SOS` trigger (`GPIO13`) with offline persistence and delivery confirmation, `medical_officer` RBAC approval of shifted baseline versions, and sleep-window protection.

# Limitations

HW-2 implements a non-certified academic prototype exploring `NASA-STD-3001` telemetry and autonomy concepts, not flight-qualified Class A human-rated avionics or clinical diagnostic hardware.
