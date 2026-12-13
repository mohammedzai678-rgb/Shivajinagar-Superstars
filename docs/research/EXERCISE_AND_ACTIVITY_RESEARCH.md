# Astronaut Exercise Countermeasures, Activity Classification & Fall/Incapacitation Research Synthesis

> **Prototype Context:** Motion rules in HW-2 (`ALERT_ENGINE_SPEC.md` §5) execute directly on the `MPU-6050` 6-axis IMU **independently of optical PPG signal quality**, ensuring physical activity tracking, prolonged-inactivity checks, and impact-plus-stillness incapacitation prompts never blind out during rapid limb movement.

---

## 1. Spaceflight Exercise Countermeasures & Aerobic Remodeling

Without vigorous daily physical loading, microgravity induces rapid multisystem deconditioning: `~1%–1.5%/month` bone mineral density loss in weight-bearing skeleton, antigravity muscle atrophy, `~9%` left ventricular mass loss within days (Perhonen et al., 2001, `10.1152/jappl.2001.91.2.645`), and impaired orthostatic tolerance (Buckey et al., 1996).

### 1.1 ISS Countermeasure Operations (`Petersen et al., 2016`)
**Petersen et al. (2016, `10.1186/s13728-016-0050-4`)** detailed the European Space Agency and ISS operational countermeasure framework across long-duration missions:
- **Daily Crew Time Allocation:** Astronauts are scheduled for **~2.5 hours per day, 6 days per week** (comprising `~60–90 minutes` of active physical loading plus equipment setup, harness adjustment, and hygiene).
- **Multi-Modal Hardware Suite:** Combines high-load resistive training on the **Advanced Resistive Exercise Device (ARED)** (squats, deadlifts, heel raises simulating free-weight inertia via vacuum cylinders) with aerobic interval and continuous endurance training on the **T2 Combined Operational Load Bearing External Resistance Treadmill** (bungee/harness tethered) and **Cycle Ergometer with Vibration Isolation and Stabilization (CEVIS)**.
- **Heart-Rate-Guided Prescription:** Flight surgeons and conditioning specialists continuously adjust workload intensity using in-flight heart-rate telemetry relative to each astronaut's personal pre-flight and evolving in-flight capacity, while crew schedule adherence relies heavily on timeline reminders.

### 1.2 In-Flight $\text{VO}_{2\text{peak}}$ & Submaximal Heart-Rate Drift (`Moore et al., 2014`)
Measuring graded maximal cycle-ergometer gas exchange and ECG across 14 ISS crewmembers (`9 men, 5 women`), **Moore et al. (2014, `10.1152/japplphysiol.01251.2013`)** established that:
- Mean $\text{VO}_{2\text{peak}}$ dropped by **`~17%` by Flight Day 15** and stabilized **`~10%–15%` below pre-flight values** across 6-month flights, with wide individual divergence governed by pre-flight fitness and achieved in-flight exercise intensity.
- **Submaximal exercise heart rate increased significantly** in flight for identical mechanical wattages even while maximal heart rate remained unchanged—proving that an astronaut's active/exercise heart-rate distribution evolves dynamically across mission phases.
- Simultaneously, **Stahn et al. (2017, `10.1038/s41598-017-15560-w`)** demonstrated that impaired convective/evaporative cooling drives core body temperature markedly higher (`> 39–40 °C`) during in-flight exercise than equivalent terrestrial workouts.

---

## 2. Accelerometer Activity Classification Methodology

Conditioning heart-rate and temperature alerts on concurrent physical activity is indispensable: a heart rate of `145 bpm` during `VIGOROUS` T2 treadmill intervals is healthy countermeasure adherence (Fraser et al., 2012, `10.3357/asem.3206.2012`; Petersen et al., 2016), whereas `145 bpm` sustained for 60 seconds during quiet `REST` is a `> 5σ` physiological anomaly (Li et al., 2017, `10.1371/journal.pbio.2001402`).

### 2.1 Short-Window Gravity/Motion Separation (`Mannini & Sabatini, 2010`; `van Hees et al., 2013`)
- **Mannini & Sabatini (2010, `10.3390/s100201154`)** showed that separating slowly varying gravitational components (`< 0.25–0.5 Hz`) from dynamic body acceleration over **1–4 second sliding windows** balances rapid state-transition tracking against feature variance, while cautioning that posture classifiers trained on `1 g` gravity vectors fail when posture/gravity assumptions change.
- **van Hees et al. (2013, `10.1371/journal.pone.0061691`)** validated orientation-independent vector-magnitude dynamic acceleration (**ENMO**, in `mg`) on wrist-worn tri-axial accelerometers, establishing clear physical intensity bands separating sedentary rest (`< ~30–45 mg`), light everyday movement (`~30–100 mg`), moderate activity (`~100–300 mg`), and vigorous exercise (`>= 300–400 mg`).

### 2.2 HW-2 Four-Class Activity Classifier & Baseline Grouping (`ALERT_ENGINE_SPEC.md` §1, §5)
HW-2 computes gravity-adaptive dynamic acceleration $a_{\text{dyn}} = \big||\mathbf{a}| - g_{\text{est}}\big|$ ($\tau = 2\text{ s}$) over **2-second windows** (`mg`) fused with 3-axis gyroscope mean angular speed (`dps`):

| Activity Enum | 2-Second Kinematic Rule (`MPU-6050`) | Baseline Bucket | Physiological & Operational Role |
|---|---|---|---|
| `REST` | Mean $a_{\text{dyn}} < 30\text{ mg}$ **AND** mean $\|\boldsymbol{\omega}\| < 20\text{ dps}$ | `"rest"` | Primary high-yield optical PPG window; anchors `provisional` (`>= 30` epochs) and `established` (`>= 120` epochs) personal baselines (Xu et al., 2013; Mishra et al., 2020). |
| `LIGHT` | Mean $a_{\text{dyn}} < 100\text{ mg}$ (and not `REST`) | `"light"` | Routine ISS floating translation, console operation, keyboard typing, light maintenance tasks (Fraser et al., 2012; Bent et al., 2020). |
| `MODERATE` | $100\text{ mg} \le \text{mean } a_{\text{dyn}} < 300\text{ mg}$ | `"active"` | Brisk movement, submaximal cycle/resistive warm-ups, EVA translation work. |
| `VIGOROUS` | Mean $a_{\text{dyn}} \ge 300\text{ mg}$ | `"active"` | Intensive T2 treadmill running, vigorous aerobic intervals, rapid dynamic tasks (Petersen et al., 2016; Zhang et al., 2015). |

**Known Single-Wrist Limitation:** As noted in [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md) and Petersen et al. (2016), stationary-handlebar `CEVIS` cycling or isometric lower-body holds can produce low wrist $a_{\text{dyn}}$ (`LIGHT`) despite high lower-limb wattage; bench validation therefore audits full `4×4` confusion matrices, macro-F1 (`>= 0.85` target), and Cohen's $\kappa$.

---

## 3. Impact, Fall, and Crew Incapacitation Detection

### 3.1 Multi-Stage Fall Detection Literature (`Bourke et al., 2007`)
**Bourke, O'Brien, & Lyons (2007, `10.1016/j.gaitpost.2006.09.012`)** evaluated tri-axial resultant vector-magnitude thresholds ($|\mathbf{a}| = \sqrt{a_x^2 + a_y^2 + a_z^2}$) across 240 simulated falls and 240 activities of daily living:
- High-energy impacts generate orientation-independent peak magnitudes around **`2.7–3.5 g`** (configured inside `MPU-6050` `±8 g` full-scale range so peaks never clip).
- Crucially, **a peak impact threshold alone produces unacceptable false alarms**—especially on the wrist, where vigorous exercise, tool strikes, or clapping routinely exceed `3.0 g`. Pairing impact detection with **sustained post-impact immobility** eliminates transient vigorous-activity false positives.

### 3.2 Microgravity vs. Partial-Gravity & Ground Interpretation
- **Ground Testing, Lunar (`0.16 g`), Martian (`0.38 g`), & Post-Landing Operations:** Captures classic gravitational falls, including post-flight orthostatic syncope collapses (Buckey et al., 1996).
- **Orbital Microgravity (`0 g`):** While astronauts do not fall to a floor under gravity, high-velocity translation collisions against hatch frames or equipment racks followed by traumatic or medical incapacitation (Summers et al., 2005) produce the exact same kinematic signature: **acute high-$g$ deceleration impact followed by motionless floating stillness**.

### 3.3 HW-2 Three-Barrier Deterministic `fall_suspected` State Machine (`ALERT_ENGINE_SPEC.md` §5)
1. **Barrier 1 — Impact Detection (`|a| >= 3.0 g`):** Logged internally; **produces zero alert on its own**.
2. **Barrier 2 — Post-Impact Stillness (`>= 20 s`):** Within `2 s` of impact, 2-second mean $a_{\text{dyn}} < 30\text{ mg}$ **and** gyroscope $|\boldsymbol{\omega}| < 10\text{ dps}$ must persist continuously for **`>= 20 seconds`**. Any normal resumed movement immediately aborts the sequence silently.
3. **Barrier 3 — Interactive Crew Check (`30 s` `"ARE YOU OK?"` Countdown):** The wearable sounds a local prompt and displays `"ARE YOU OK?"` with a 30-second touch/button cancellation timer (dismissal logged transparently as `fall_prompt_dismissed`). Only if the crewmember fails to respond within `30 s` does HW-2 raise a **`RED` system alert (`rule = fall_suspected`)**.

Complementarily, prolonged non-sleep daytime stillness (`>= 30 min` while monitoring outside a scheduled sleep window; Barger et al., 2014) triggers a gentle non-alarming `AMBER` check (`rule = inactivity`).
