# HW-2 Biomedical Sensor Validation Protocol

**Scope:** Experimental validation protocol comparing HW-2 wearable prototype outputs (`MAX30102` HR & SpO2, `MAX30205` wrist skin temperature, `MPU6050` activity classification) against commercial/laboratory reference instruments.

> [!IMPORTANT]
> **Regulatory & Scientific Scope:** HW-2 is an engineering and aerospace-biomedical research prototype—**not** a certified clinical medical device. Comparison against a commercial chest-strap ECG or fingertip pulse oximeter evaluates **concurrent engineering agreement**, *not* clinical gold-standard certification (which for pulse oximetry requires invasive arterial blood gas co-oximetry `SaO2` across controlled desaturation plateaus `70%–100%` per ISO 80601-2-61).

---

## 1. Reference Instruments & Measurands

| HW-2 Sensor & Metric | Recommended Reference Device | Measurand Caveat |
|---|---|---|
| **MAX30102 Heart Rate (`bpm`)** | Chest-strap 1-lead ECG monitor (e.g., Polar H10, 130 Hz ECG / R-R intervals) or 3-lead bench ECG | Optical PPG measures pulse rate (`PR`), which lags electrical HR slightly and degrades under low perfusion or motion. |
| **MAX30102 SpO2 (`%`)** | Cleared transmittance fingertip pulse oximeter (e.g., Masimo MightySat / Nonin Onyx Vantage 9590) | `MAX30102` reflectance SpO2 uses an **uncalibrated** empirical ratio-of-ratios curve (`calibrated: false`) until two-wavelength empirical calibration is performed; normoxic trials (`95%–100%`) cannot validate hypoxic accuracy. |
| **MAX30205 Skin Temp (`°C`)** | Calibrated NIST-traceable surface thermistor / platinum RTD taped adjacent (within 15 mm) on the dorsal/ventral wrist with equal thermal insulation | Validates **local wrist skin surface temperature** (`~28–36 °C` typical), **never** core body temperature (tympanic/oral/esophageal). |
| **MPU6050 Activity (`REST` / `LIGHT` / `MODERATE` / `VIGOROUS`)** | Synchronized video / observer time-stamped protocol script (+ optional reference research accelerometry such as ActiGraph wGT3X-BT) | Evaluates epoch classification accuracy and motion-artefact flag sensitivity across scripted movements. |

---

## 2. Clock Synchronization & Trial Setup

1. Synchronize the base station to NTP (or manual reference clock) and verify the ESP32 `DS3231` UTC clock matches the reference data-logger clock within `±0.5 s` before each session (`time_src` must be `ntp` or `rtc`).
2. Secure the HW-2 optical/thermal probe snugly at the measurement site (finger pad or dorsal wrist over radial/ulnar bed, avoiding bone prominences) with an opaque light-shielding strap to prevent ambient 50/60 Hz flicker saturation.
3. Wait for sensor warm-up (`≥ 30 s` for `MAX30102` auto-gain/DC settling; `≥ 180 s` thermal equilibration for `MAX30205` skin-contact steady state) before marking `T0` of Trial Window 1.

---

## 3. Five-Condition Experimental Matrix

Each participant (`N ≥ 5` recommended for prototype characterization, recording Fitzpatrick skin tone I–VI to audit optical bias per Sjoding et al., 2020) completes five structured conditions (`≥ 5 minutes` per condition, `300` 1-second samples/trial):

| Condition ID | Protocol Description | Purpose |
|---|---|---|
| **C1 — Seated Rest** | Quiet seated rest, forearm supported at heart level, breathing normally | Baseline resting HR, SpO2, skin temp agreement, and zero-false-alarm verification |
| **C2 — Controlled Limb Movement** | Metronome-paced wrist flexion/pronation (`0.5 Hz` then `1.5 Hz`) and keyboard typing | Evaluates `MOTION` quality gating and suppression of motion-induced false HR/SpO2 alerts |
| **C3 — Contact & Perfusion Perturbation** | Intentional strap loosening (2 mm air gap), ambient light exposure, and cold-pack peripheral vasoconstriction | Verifies `NO_CONTACT`, `SATURATED`, and `LOW_PERFUSION` → `UNRELIABLE` transitions |
| **C4 — Graded Physical Activity** | Walking (`LIGHT`), brisk stepping (`MODERATE`), and stationary cycling / squats (`VIGOROUS`), followed by 3 min recovery | Validates `MPU6050` activity classification and activity-conditioned HR baseline tracking |
| **C5 — Network Interruption** | Disable Wi-Fi AP for 3 minutes mid-session while triggering an alert and an SOS test, then restore Wi-Fi | Verifies 0% sample loss via `LittleFS` history backfill and 100% SOS delivery on reconnect |

---

## 4. Statistical Equations & Reporting Rules

All paired 1 Hz (or 10-second synchronized window mean) comparisons between HW-2 (`y_i`) and reference (`x_i`) over `M` paired observations MUST report both **quality-filtered (`q == GOOD`)** accuracy and the **Signal-Quality Exclusion Rate** separately—never silently dropping inconvenient points without reporting how often the sensor produced `UNRELIABLE`:

1. **Signal-Quality Yield & Exclusion Rate:**
   $$\text{Exclusion Rate (\%)} = 100 \times \frac{N_{\text{total}} - N_{\text{GOOD}}}{N_{\text{total}}}$$
2. **Mean Bias (Systematic Offset):**
   $$\text{Bias} = \frac{1}{M}\sum_{i=1}^{M}(y_i - x_i)$$
3. **Mean Absolute Error (MAE):**
   $$\text{MAE} = \frac{1}{M}\sum_{i=1}^{M}|y_i - x_i|$$
4. **Root Mean Squared Error ($A_{\text{rms}}$ / RMSE):**
   $$\text{RMSE} = \sqrt{\frac{1}{M}\sum_{i=1}^{M}(y_i - x_i)^2}$$
5. **Bland–Altman 95% Limits of Agreement (LoA)** *(Bland & Altman, 1986; corrected for repeated measures per subject when pooling)*:
   $$\text{LoA}_{95\%} = \text{Bias} \pm 1.96 \cdot s_d, \quad s_d = \sqrt{\frac{1}{M-1}\sum_{i=1}^{M}\big((y_i - x_i) - \text{Bias}\big)^2}$$
6. **Activity Classification Metrics (`MPU6050`):**
   * 4×4 confusion matrix (`REST`, `LIGHT`, `MODERATE`, `VIGOROUS`), per-class precision/recall/F1, macro-F1, and unweighted/quadratic-weighted Cohen's $\kappa$.

---

## 5. Engineering Acceptance Benchmarks (Prototype Targets)

| Measurand (Condition) | Prototype Engineering Target (`q == GOOD`) | Reference Context |
|---|---|---|
| **Heart Rate (C1 Rest)** | `MAE ≤ 3.0 bpm`, `RMSE ≤ 5.0 bpm`, yield `≥ 90%` | Comparable to wrist/finger research PPG at rest |
| **Heart Rate (C4 Post-step / Steady Light Activity)** | `MAE ≤ 6.0 bpm`, or explicit `MOTION` flag during high-jerk transients | Prevents false `RED`/`AMBER` tachycardia alarms from cadence locking |
| **SpO2 (C1 Normoxic Rest, Post Two-Point Offset Calibration)** | `RMSE ≤ 3.5%` over normoxic test range *(uncalibrated mode reported with raw bias)* | Note: ISO 80601-2-61 `Arms ≤ 4%` (reflectance/ear/wrist) requires `70–100%` `SaO2` clinical lab testing |
| **Skin Temperature (C1 Equilibrated)** | `MAE ≤ 0.25 °C` vs adjacent surface thermistor | `MAX30205` IC accuracy is `±0.1 °C` (37–39 °C); remaining error is thermal contact resistance |
| **Activity State (C1 + C4)** | Macro-F1 `≥ 0.85` across scripted stationary/ambulatory epochs | Validated via synchronized observer labels |
| **Contact Fault Detection (C3)** | `≥ 98%` of lifted-probe seconds flagged `NO_CONTACT` / `UNRELIABLE` within `≤ 2 s` | Prevents noise from being logged as physiological HR/SpO2 |

Data recording sheets and analysis templates are located in [SENSOR_ACCURACY.md](file:///c:/Users/moham/Desktop/starforge/docs/testing/SENSOR_ACCURACY.md).
