# HW-2 Sensor Accuracy & Reference Comparison Report

**Methodology Reference:** [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md)  
**Automated Evaluator:** [evaluate_accuracy.py](file:///c:/Users/moham/Desktop/starforge/tests/validation/evaluate_accuracy.py)

---

## 1. Current Verification Status (Honest Disclosure)

> [!WARNING]
> **Physical Bench Trial Status: PENDING HARDWARE EXECUTION**  
> Per Engineering Rules #1 and #11 (*"Never fabricate sensor readings"* and *"Never claim accuracy or battery life without experimental evidence"*), no numerical accuracy figures are claimed in this document prior to physical wear trials against reference devices.
>
> All software, statistical pipelines (`Bias`, `MAE`, `RMSE`, Bland–Altman `95% LoA`, Signal-Quality Exclusion accounting, and Activity Confusion Matrix / Cohen's $\kappa$), and CSV templates required to execute and score the bench protocol are implemented and verified (`pytest tests/validation/test_evaluate_accuracy.py`).

---

## 2. Known Sensor Physics & Prototype Constraints

1. **MAX30102 Heart Rate (`bpm`):**
   * Derived from 100 Hz infrared (`880 nm`) PPG peak-to-peak inter-beat intervals (`IBI`) after DC removal and bandpass filtering (`0.5–4.0 Hz`).
   * Motion cadence during vigorous arm swing overlaps cardiac frequencies (`1.5–3.0 Hz`); `hw2_core` flags high-ENMO + irregular-IBI epochs as `Quality::MOTION` (`UNRELIABLE`) rather than outputting corrupted BPM.
2. **MAX30102 SpO2 (`%`) — Uncalibrated Ratio-of-Ratios:**
   * Computes $R = \frac{AC_{\text{RED}}/DC_{\text{RED}}}{AC_{\text{IR}}/DC_{\text{IR}}}$ and applies the generic quadratic Maxim application-note curve (`SpO2 ≈ 104 - 17R` / empirical polynomial), explicitly marked `"calibrated": false` in every telemetry packet.
   * **Limitation:** Wrist reflectance geometry, LED wavelength tolerances, optical crosstalk, and epidermal melanin absorption (Sjoding et al., 2020) shift $R$ relative to fingertip transmittance probes. Medical-grade SpO2 claims are strictly prohibited.
3. **MAX30205 Skin Temperature (`°C`):**
   * Factory-calibrated IC accuracy is `±0.1 °C` across `37.0–39.0 °C` (`±0.25 °C` across `15–45 °C`), **measuring local wrist skin temperature** (`site: "skin"`).
   * **Limitation:** Wrist skin temperature normally lies `2–6 °C` below core body temperature and varies with ambient cabin air flow, suit cooling loops, and vasoconstriction; trend alerting therefore compares against the individual's **own wrist skin baseline**, never a fixed `37.0 °C` core fever cut-off.
4. **MPU6050 Activity & Orientation:**
   * Classifies 2-second dynamic acceleration (`ENMO`, `mg`) and angular rate (`dps`) into `REST`, `LIGHT`, `MODERATE`, and `VIGOROUS`.
   * **Microgravity Limitation:** In `0 g`, static accelerometer pitch/roll relative to a gravity vector is physically undefined; firmware sets `orientation_ref = "none"` when `|a| << 1 g` and relies on gyroscope integration for short-horizon rotational motion.

---

## 3. Bench Execution Workflow

1. Record synchronized 1 Hz data from the HW-2 wearable (`/api/v1/reports/astronauts/{id}/vitals.csv`) alongside the reference ECG chest strap, reference fingertip pulse oximeter, adjacent calibrated surface thermistor, and observer activity labels across Conditions **C1–C5** defined in [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md).
2. Merge timestamps into a paired CSV with header:
   ```csv
   ts,ref_hr,hw2_hr,hw2_hr_q,ref_spo2,hw2_spo2,hw2_spo2_q,ref_temp,hw2_temp,hw2_temp_q,ref_activity,hw2_activity
   ```
3. Run the automated validation evaluator:
   ```powershell
   python tests/validation/evaluate_accuracy.py --csv bench_trials_all.csv --out data/validation_report.json
   ```
4. Populate the empirical results table below verbatim from `data/validation_report.json`.

---

## 4. Bench Results Recording Table (To Be Populated From Physical Trials)

| Measurand | Condition | Reference Device | Trials / Samples (`N_total`) | Valid Paired (`N_GOOD`) | Quality Exclusion (`%`) | Bias | MAE | RMSE | 95% Bland–Altman LoA | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| Heart Rate (`bpm`) | C1 Seated Rest | *Pending (e.g. Polar H10)* | — | — | — | — | — | — | — | Pending bench |
| Heart Rate (`bpm`) | C2 Limb Motion | *Pending* | — | — | — | — | — | — | — | Pending bench |
| Heart Rate (`bpm`) | C4 Graded Activity | *Pending* | — | — | — | — | — | — | — | Pending bench |
| SpO2 (`%`, uncal.) | C1 Normoxic Rest | *Pending (e.g. Nonin 9590)* | — | — | — | — | — | — | — | Pending bench |
| Skin Temp (`°C`) | C1 Equilibrated | *Pending (NIST thermistor)* | — | — | — | — | — | — | — | Pending bench |
| Activity (`4-class`) | C1 + C4 Scripted | *Observer / Video Labels* | — | — | — | — | Macro-F1: — | $\kappa$: — | Acc: — | Pending bench |
