# HW-2 Aerospace Biomedical & Sensor Research Overview

> **Research Prototype Disclaimer:** HW-2 ("Astronaut Vitals Wearable") is an engineering and aerospace-biomedical **research prototype**, not a certified clinical medical device. In accordance with [ALERT_ENGINE_SPEC.md](file:///c:/Users/moham/Desktop/starforge/protocol/ALERT_ENGINE_SPEC.md), peer-reviewed literature, agency standards, and manufacturer datasheets in this corpus justify **methodology, physiological context, signal-quality gating, and validation statistics**—never clinical diagnostic thresholds. Each crewmember's operational reference distribution is learned longitudinally from their own quality-gated measurements.

---

## 1. Purpose and Scope of the Research Corpus

Human spaceflight subjects crewmembers to an extraordinary combination of physiological stressors: immediate loss of gravitational hydrostatic gradients, cephalad fluid redistribution, plasma volume contraction, altered baroreflex and cardiac chamber remodeling, impaired convective heat dissipation, circadian misalignment across 90-minute orbital light/dark cycles, high daily countermeasure exercise loads, galactic cosmic radiation, and—for cis-lunar and Mars exploration—severe communication latency that precludes real-time Mission Control telemedicine (Hughson et al., 2018; Garrett-Bakelman et al., 2019; Patel et al., 2020; `NASA-STD-3001` Vol. 1 Rev. C, 2023).

The HW-2 research program bridges this aerospace-biomedical literature directly to the hardware, firmware (`firmware/lib/hw2_core/`), backend (`backend/app/alerts/`, `backend/app/baseline/`), validation pipeline (`docs/biomedical/VALIDATION_PROTOCOL.md`), and local offline Retrieval-Augmented Generation (RAG) assistant (`ai/`).

The verified corpus stored in [research_sources.json](file:///c:/Users/moham/Desktop/starforge/knowledge_base/research_sources.json) and [knowledge_base/documents/notes/](file:///c:/Users/moham/Desktop/starforge/knowledge_base/documents/notes) comprises **48 primary verified sources** spanning all **12 normative domain categories** defined in [DATA_FORMATS.md](file:///c:/Users/moham/Desktop/starforge/protocol/DATA_FORMATS.md):

| Normative Category Key | Domain Scope | Representative Verified Citations |
|---|---|---|
| `spaceflight_cardiovascular` | Hemodynamics, cardiac output, vascular stiffness, orthostatic tolerance | Hughson et al. (2018); Norsk et al. (2015); Buckey et al. (1996); Fu et al. (2019) |
| `microgravity_cardiovascular_adaptation` | Fluid shifts, ventricular unloading, baroreflex & autonomic remodeling | Perhonen et al. (2001); Norsk et al. (2015); Buckey et al. (1996) |
| `heart_rate_monitoring` | Spaceflight Holter/actigraphy HR, nocturnal HRV, wearable optical PPG HR | Fraser et al. (2012); Xu et al. (2013); Mishra et al. (2020); Bent et al. (2020) |
| `spo2_monitoring` | Dual-wavelength oximetry physics, calibration limits, melanin optical bias | Allen (2007); Jubran (2015); Sjoding et al. (2020); ISO 80601-2-61 (2017); FDA (2013) |
| `thermoregulation` | Spaceflight core hyperthermia ('space fever'), distal wrist skin vs. core circadian phase | Stahn et al. (2017); Kräuchi & Wirz-Justice (1994); Taylor et al. (2014) |
| `activity_exercise` | ISS exercise countermeasures (ARED/T2/CEVIS), `VO2peak`, ENMO accelerometry, fall detection | Petersen et al. (2016); Moore et al. (2014); van Hees et al. (2013); Mannini & Sabatini (2010); Bourke et al. (2007) |
| `sleep_circadian` | Spaceflight sleep curtailment, hypnotic usage, circadian misalignment & skin temp | Barger et al. (2014); Flynn-Evans et al. (2016); Xu et al. (2013) |
| `long_duration_spaceflight` | Year-long multi-omic Twins Study, Mars 'Red' risks, hallmarks of spaceflight biology | Garrett-Bakelman et al. (2019); Patel et al. (2020); Afshinnekoo et al. (2020) |
| `monitoring_technologies` | Personal wearable physiomes, RAG architecture, IC hardware specifications | Li et al. (2017); Lewis et al. (2020); `MAX30102`, `MAX30205`, `MPU-6050`, `DS3231`, `ESP32-WROOM-32` |
| `space_medicine_emergency` | Crew health standards, in-flight medical contingencies, safe RL boundaries | `NASA-STD-3001` Vol. 1 (2023); Summers et al. (2005); García & Fernández (2015) |
| `radiation_health` | Galactic cosmic rays (HZE), solar particle events, Apollo CVD debate & critique | Cucinotta & Durante (2006); Delp et al. (2016); Cucinotta et al. (2016) |
| `sensor_reliability_signal_processing` | PPG motion artefacts, Bland–Altman LoA, robust MAD/modified-z, CUSUM, EWMA | Zhang et al. (2015); Bland & Altman (1986); Leys et al. (2013); Iglewicz & Hoaglin (1993); Page (1954); Roberts (1959) |

---

## 2. Traceability Matrix: Literature to HW-2 Engineering Decisions

Every major mathematical and architectural mechanism in HW-2 traces directly to peer-reviewed findings or official hardware specifications:

1. **N-of-1 Activity-Stratified Personal Baselines (`rest`, `light`, `active`):**
   * *Scientific Rationale:* Inter-individual physiological variance exceeds intra-individual resting dispersion, and microgravity shifts cardiovascular, exercise, and thermal set-points away from 1 g population norms (Garrett-Bakelman et al., 2019; Li et al., 2017; Fraser et al., 2012; Moore et al., 2014; Stahn et al., 2017).
   * *HW-2 Implementation:* Nightly backend learning over quality-gated (`>= 45/60 GOOD`), activity-uniform (`>= 80%`) 60-second epochs per astronaut, versioned with `medical_officer` sign-off whenever `|Δcenter| > 1.0 scale` (`ALERT_ENGINE_SPEC.md` §6).
2. **Robust Median / Scaled MAD (`1.4826 * MAD`) & Modified Z-Score Outlier Rejection (`|z| > 3.5`):**
   * *Scientific Rationale:* Sample mean and standard deviation have a `0%` breakdown point—a single optical motion spike inflates variance and masks subsequent anomalies. Median and `1.4826 * MAD` achieve a `50%` breakdown point (Leys et al., 2013), while gating baseline updates at `|M_i| > 3.5` prevents unlabelled anomalies from corrupting the reference baseline (Iglewicz & Hoaglin, 1993).
   * *HW-2 Implementation:* `s = max(1.4826 * MAD, scale_floor)` prevents MAD implosion on quantized telemetry (`3.0 bpm`, `1.0%`, `0.20 °C`), and epochs exceeding `3.5` scale units are excluded from baseline updates.
3. **Sequential Persistence, Hysteresis, and EWMA Drift Separation:**
   * *Scientific Rationale:* Accumulating continuous evidence over time eliminates single-sample false alarms while remaining sensitive to sustained shifts (Page, 1954; Mishra et al., 2020), whereas low-`α` geometric moving averages (`α = 0.05`) cleanly isolate multi-day drift without adding phase lag to acute emergency thresholds (Roberts, 1959).
   * *HW-2 Implementation:* Separate onset (`T_amber`, `T_red`), escalation (`T_escalate`), clearing (`T_clear` with `hyst = 0.5`), multi-sensor acceleration (`k = 0.5`), and display-only epoch EWMA (`α = 0.05`).
4. **First-Class `UNRELIABLE` Optical & Thermal Fault States:**
   * *Scientific Rationale:* Wrist reflectance PPG pulsatility (`AC/DC < 2%`) collapses under low perfusion, loose contact, ambient saturation, or arm-swing cadence overlap (`1.5–3.5 Hz`) (Allen, 2007; Zhang et al., 2015; Bent et al., 2020; ISO 80601-2-61, 2017).
   * *HW-2 Implementation:* `NO_CONTACT`, `SATURATED`, `LOW_PERFUSION`, `MOTION`, and `STALE` force `output_state = UNRELIABLE`—never rendered green, never counted as normal, and raising `monitoring_degraded` after `T_degraded`.
5. **Gravity-Adaptive `ENMO` Accelerometry & Three-Barrier Fall/Incapacitation Prompt:**
   * *Scientific Rationale:* Standard `ENMO = ||a| - 1 g|` removes rotational tilt sensitivity on Earth (van Hees et al., 2013; Mannini & Sabatini, 2010) but breaks in `0 g`. Peak impact thresholds (`>= 3.0 g`) alone suffer high wrist false positives unless followed by post-impact stillness verification (Bourke et al., 2007).
   * *HW-2 Implementation:* `a_dyn = ||a| - g_est|` (`τ = 2 s` low-pass) works identically in `1 g`, `0 g`, lunar `0.16 g`, and Martian `0.38 g`; `fall_suspected` requires `|a| >= 3.0 g` → `>= 20 s` stillness (`a_dyn < 30 mg`, `gyro < 10 dps`) → unacknowledged 30 s `"ARE YOU OK?"` countdown.
6. **Peripheral Wrist Skin Temperature vs. Core Temperature Honesty:**
   * *Scientific Rationale:* Distal wrist skin temperature lies `2–6 °C` below core temperature, varies with local strap insulation and convection, and oscillates `~180°` out of phase with core temperature across the circadian sleep cycle due to cutaneous vasodilation/vasoconstriction (Kräuchi & Wirz-Justice, 1994; Taylor et al., 2014; `MAX30205` Datasheet).
   * *HW-2 Implementation:* Every temperature reading is tagged `site: "skin"` (`"skin temperature, not core"` in `ai/interfaces.py`) and evaluated strictly against the wearer's own wrist-skin baseline.
7. **Deterministic Safety Shield vs. Offline Safe RL & Provenance-Grounded Local RAG:**
   * *Scientific Rationale:* Online trial-and-error RL exploration is unsafe on human health alarms (García & Fernández, 2015), and parametric LLMs hallucinate without non-parametric retrieval grounding (Lewis et al., 2020) and deep-space offline capability (Patel et al., 2020).
   * *HW-2 Implementation:* Critical-path alerting is 100% deterministic C++/Python; RL research runs strictly offline in simulation; local Ollama answers combine SQL-computed `DataFact` telemetry with verified Qdrant literature chunks.

---

## 3. Guide to Companion Synthesis Documents

- [SPACEFLIGHT_BIOMEDICAL_RESEARCH.md](file:///c:/Users/moham/Desktop/starforge/docs/research/SPACEFLIGHT_BIOMEDICAL_RESEARCH.md) — Multi-system physiological adaptation across short- and long-duration missions, circadian/sleep disruption, space radiation radiobiology, and deep-space medical autonomy.
- [CARDIOVASCULAR_RESEARCH.md](file:///c:/Users/moham/Desktop/starforge/docs/research/CARDIOVASCULAR_RESEARCH.md) — Cephalad fluid shifts, stroke volume/cardiac output remodeling, orthostatic intolerance, nocturnal HRV, PPG heart-rate physics, and cadence-artifact gating.
- [SPO2_RESEARCH.md](file:///c:/Users/moham/Desktop/starforge/docs/research/SPO2_RESEARCH.md) — Dual-wavelength reflectance spectrophotometry, ratio-of-ratios calibration limits, melanin/skin-pigmentation bias, dyshemoglobin blindness, and ISO/FDA validation frameworks.
- [THERMOREGULATION_RESEARCH.md](file:///c:/Users/moham/Desktop/starforge/docs/research/THERMOREGULATION_RESEARCH.md) — Microgravity convective boundary-layer impairment, exercise hyperthermia ('space fever'), distal wrist-skin circadian phase inversion, and `MAX30205` thermal metrology.
- [MICROGRAVITY_RESEARCH.md](file:///c:/Users/moham/Desktop/starforge/docs/research/MICROGRAVITY_RESEARCH.md) — Physics of `0 g` unloading across fluid columns, thermal convection, and MEMS inertial sensing (`orientation_ref = "none"`, adaptive `g_est` ENMO).
- [EXERCISE_AND_ACTIVITY_RESEARCH.md](file:///c:/Users/moham/Desktop/starforge/docs/research/EXERCISE_AND_ACTIVITY_RESEARCH.md) — ISS ARED/T2/CEVIS countermeasure schedules, `VO2peak` kinetics, 4-class dynamic accelerometry, stillness/sleep gating, and impact-plus-stillness fall detection.
- [SPACE_MEDICINE_PROTOCOLS.md](file:///c:/Users/moham/Desktop/starforge/docs/research/SPACE_MEDICINE_PROTOCOLS.md) — `NASA-STD-3001` Levels of Care, caution/warning triage, hardware SOS persistence, medical-officer baseline governance, safe RL shields, and grounded RAG safety rules.
- [RESEARCH_BIBLIOGRAPHY.md](file:///c:/Users/moham/Desktop/starforge/docs/research/RESEARCH_BIBLIOGRAPHY.md) — Master formatted bibliography of all 48 verified sources grouped by domain with DOIs, official URLs, licensing status, and curated note links.
