# Cardiovascular Physiology & Optical Heart-Rate Research Synthesis

> **Methodological Boundary:** Numeric parameters in HW-2's heart-rate engine (`scale_floor = 3.0 bpm`, `z_amber = 3.0`, `z_red = 5.0`, `T_amber = 60 s`, `T_red = 20 s`) are configurable research-prototype engineering defaults—**not** clinical arrhythmia or hemodynamic diagnostic cut-offs extracted from papers.

---

## 1. Spaceflight Cardiovascular Physiology

### 1.1 Cephalad Fluid Shift, Vasodilation, and Cardiac Output Paradox
Upon insertion into microgravity, loss of the head-to-foot hydrostatic pressure column shifts ~1.5–2.0 L of venous blood and interstitial fluid from the lower extremities into the intrathoracic and cephalic compartments (Hughson et al., 2018, `10.1038/nrcardio.2017.157`). Within 24–48 hours, neurohumoral regulation reduces plasma volume by ~10%–15%.

For decades, short Space Shuttle flights suggested cardiac output returned to terrestrial baselines after fluid contraction. However, **Norsk et al. (2015, `10.1113/jphysiol.2014.284869`)** demonstrated across 3–6 month ISS missions (`n = 8`) that chronic microgravity produces a sustained **35% increase in stroke volume** and **41% increase in cardiac output** relative to seated upright 1 g reference values, accompanied by a **39% reduction in systemic vascular resistance** and an **8–10 mmHg decrease in 24-hour ambulatory arterial blood pressure**—while mean heart rate remained largely unchanged and plasma norepinephrine did not surge. Mechanical unloading of the thoracic cage reduces intrathoracic pressure, distending cardiac chambers even as total blood volume is reduced.

### 1.2 Myocardial Unloading, Arterial Stiffening, and Daily HR Shifts
- **Ventricular Mass Plasticity:** Without high-load exercise, chronic reduction in upright gravitational cardiac work induces reversible myocardial atrophy; Perhonen et al. (2001, `10.1152/jappl.2001.91.2.645`) measured a `9.1%` reduction in left ventricular mass via cardiac MRI after just 10 days of spaceflight (`n = 4`) and `8.0%–15.6%` reductions over 6–12 weeks of bed rest.
- **Vascular Aging:** Six-to-twelve-month orbital flights increase carotid intima-media thickness and arterial stiffness equivalent to 10–20 years of terrestrial aging (Hughson et al., 2018; Garrett-Bakelman et al., 2019, `10.1126/science.aau8650`).
- **Ambulatory Heart Rate Compression in `0 g`:** Using 24-hour Holter ECG and multi-site actigraphy on the ISS, **Fraser et al. (2012, `10.3357/asem.3206.2012`)** showed that because floating cabin work removes upright antigravity postural load, non-exercise daytime heart rate drops closer to resting values—punctuated by sharp tachycardia peaks during scheduled aerobic and resistive workouts.
- **Nocturnal Autonomic Remodeling:** **Xu et al. (2013, `10.1152/ajpregu.00423.2012`)** found that high-frequency heart rate variability (cardiac vagal modulation) is depressed during in-flight sleep despite stable mean sleeping heart rate, and **Fu et al. (2019, `10.1161/CIRCULATIONAHA.119.041050`)** observed blunted nocturnal dipping of blood pressure and heart rate in 12 ISS astronauts.

### 1.3 Post-Flight Orthostatic Intolerance vs. Countermeasure Efficacy
Upon return to gravity (Earth landing, or future Mars `0.38 g` landing), hydrostatic venous pooling returns instantaneously against a hypovolemic, remodeled cardiovascular system:
- After 9–14 day Shuttle missions without heavy resistive exercise, **Buckey et al. (1996, `10.1152/jappl.1996.81.1.7`)** found that **64% (9 of 14)** of astronauts failed a 10-minute quiet stand test on landing day. All crewmembers exhibited marked compensatory upright tachycardia, while presyncopal non-finishers failed to mount adequate peripheral vasoconstriction.
- Conversely, **Fu et al. (2019)** showed that among 12 ISS astronauts performing modern daily endurance/ARED resistive countermeasures plus landing-day saline/fluid loading, **0 of 12** experienced orthostatic hypotension or presyncope during 24 hours of post-landing daily living, although compensatory upright tachycardia persisted during ambulation.

---

## 2. Wearable Personal Heart-Rate Baselines & Anomaly Detection

Terrestrial digital-health cohorts confirm that static population heart-rate cut-offs (e.g., `60–100 bpm` clinical resting bradycardia/tachycardia rules) perform poorly for continuous wearables because healthy resting heart rates vary from `< 45 bpm` in endurance-trained astronauts to `> 80 bpm` across individuals, while each person's own resting distribution is tightly bounded:

- **Li et al. (2017, `10.1371/journal.pbio.2001402`)** tracked longitudinal wearable HR, skin temperature, and activity (`> 250,000` daily measurements), proving that activity-stratified personal deviations (`ΔHR` above personal resting baseline, paired with skin warming) detect physiological stress and early presymptomatic illness days before clinical signs.
- **Mishra et al. (2020, `10.1038/s41551-020-00640-6`)** demonstrated across 5,262 smartwatch users that restricting optical HR streams to low-activity/resting windows and applying rolling non-parametric medians plus cumulative persistence statistics (CuSum) detected pre-symptomatic autonomic shifts in 63% of confirmed COVID-19 cases while bounding false-positive alerts.

---

## 3. Optical Photoplethysmography (PPG) Physics & Error Sources

HW-2 estimates pulse rate (`hr`, in `bpm`) from the `MAX30102` integrated optical reflectance sensor (`660 nm` red and `880 nm` near-infrared LEDs, 18-bit $\Sigma\Delta$ ADC, `100 Hz` sampling on `I2C-A` at `0x57`; Analog Devices `MAX30102` Datasheet, 2018).

### 3.1 Pulsatile Signal Ratio & Vulnerability
As detailed by **Allen (2007, `10.1088/0967-3334/28/3/R01`)**, only `~0.1%–2.0%` of backscattered light intensity in reflectance PPG corresponds to cardiac-synchronous arterial blood-volume pulsation (`AC`); the remaining `> 98%` is quasi-static absorption/scatter (`DC`) from epidermis, bone, venous blood, and non-pulsatile tissue. Moreover, dorsal/ventral wrist vascular beds exhibit substantially weaker `AC/DC` perfusion modulation than fingertip capillary beds.

### 3.2 Dominant Sources of Wearable PPG HR Error
1. **Locomotion & Hand/Tendon Motion Artefacts (Cadence Locking):**
   - **Bent et al. (2020, `10.1038/s41746-020-0226-6`)** evaluated wrist optical HR sensors against chest ECG across 53 subjects (Fitzpatrick skin types I–VI), finding that **physical activity was the primary driver of inaccuracy** (`~30%` higher MAE during walking and rhythmic keyboard typing than at seated rest, alongside frequent dropouts).
   - **Zhang, Pi, & Liu (2015, `10.1109/TBME.2014.2359372`, TROIKA)** showed that during intense exercise, arm-swing frequencies and harmonics (`1.5–3.5 Hz`, equivalent to `90–210 bpm`) overlap the cardiac passband (`0.5–4.0 Hz`) with optical amplitudes `10×–50×` larger than the true arterial pulse. Without synchronous accelerometry gating, peak detectors lock onto step/arm cadence.
2. **Peripheral Vasoconstriction & Contact Pressure:**
   - Cold stress, orthostatic sympathetic vasoconstriction (Buckey et al., 1996), or an overly tight wristband collapses dermal arteriolar pulsatility (`LOW_PERFUSION`), whereas a loose strap introduces a `NO_CONTACT` air gap or admits `50/60 Hz` cabin lighting flicker that clips the 18-bit ADC (`SATURATED`).
3. **Pulse Rate vs. Electrical ECG Heart Rate:**
   - Optical PPG measures peripheral mechanical **pulse rate** (`PR`), which lags electrical R-R intervals by pulse transit time (`~150–250 ms`) and can miss under-perfused premature ectopic beats.

---

## 4. Direct Mapping to HW-2 Firmware & Alert Engine (`ALERT_ENGINE_SPEC.md`)

| Physiological / Optical Challenge | Literature Basis | HW-2 Design Solution |
|---|---|---|
| Microgravity & training shift resting vs. exercise HR distributions | Fraser et al. (2012); Moore et al. (2014); Norsk et al. (2015); Garrett-Bakelman et al. (2019) | Activity-grouped personal baselines (`rest`, `light`, `active`) updated nightly from `>= 45/60 GOOD` uniform 60-s epochs; version shifts `|Δcenter| > 1.0 scale` require `medical_officer` review. |
| Single motion spikes inflate classical `mean ± SD` variance | Leys et al. (2013); Iglewicz & Hoaglin (1993) | Two-sided robust z-score `z = (x - median) / max(1.4826 * MAD, 3.0 bpm)`; epochs with `|z| > 3.5` excluded from baseline updates. |
| Transient posture shifts vs. sustained tachycardia/bradycardia | Page (1954); Mishra et al. (2020); Li et al. (2017) | Persistence required before alerting (`T_amber = 60 s` at `|z| >= 3.0`, `T_red = 20 s` at `|z| >= 5.0`, halved via `k = 0.5` when corroborated by SpO2 or temp; `T_clear = 60 s` with `0.5 z` hysteresis). |
| Cadence locking, typing artefacts, vasoconstriction, loose probe | Allen (2007); Zhang et al. (2015); Bent et al. (2020); `MAX30102` Datasheet | Multi-gate quality classifier (`NO_CONTACT`, `SATURATED`, `LOW_PERFUSION`, `MOTION` from `MPU-6050` ENMO + IBI irregularity). Non-`GOOD` or `> 10 s` stale forces `UNRELIABLE`—never `GREEN`—and triggers `monitoring_degraded` after `120 s`. |
| Baseline-learning bootstrap before 30 resting epochs exist | `NASA-STD-3001` Vol. 1; García & Fernández (2015) | Configurable engineering safety-net bounds (`AMBER < 45 | > 150 bpm`; `RED < 40 | > 180 bpm`) act as an invariant deterministic shield across all activities. |
