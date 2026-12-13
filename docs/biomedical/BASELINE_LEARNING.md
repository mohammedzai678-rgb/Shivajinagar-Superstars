# HW-2 Individual Baseline Learning Engine

**Implementation:** [backend/app/baseline/engine.py](file:///c:/Users/moham/Desktop/starforge/backend/app/baseline/engine.py) · [backend/app/baseline/cusum.py](file:///c:/Users/moham/Desktop/starforge/backend/app/baseline/cusum.py)  
**Normative Specification:** [ALERT_ENGINE_SPEC.md](file:///c:/Users/moham/Desktop/starforge/protocol/ALERT_ENGINE_SPEC.md) §6

---

## 1. Scientific Rationale: Why Population Cut-Offs Fail in Spaceflight

Fixed population thresholds (such as a generic `60–100 bpm` resting heart-rate band or a `37.0 °C` core temperature expectation) fail for astronaut wearable monitoring for three documented physiological reasons:

1. **Inter-Individual Athlete & Crew Variability:** Trained astronauts frequently exhibit resting heart rates between `44` and `58 bpm`; a heart rate of `88 bpm` at quiet rest represents a benign value for a general clinic chart yet may represent a `+4 SD` autonomic stress or febrile deviation for a crew member whose true resting median is `52 bpm` (Li et al., 2017; Mishra et al., 2020).
2. **Microgravity Adaptation Shifts:** Cephalad fluid redistribution, plasma volume contraction, baroreflex remodelling, and thermal shifts during long-duration flight alter each astronaut's steady-state cardiovascular and thermoregulatory set-points over weeks (Hughson et al., 2018; Norsk et al., 2015; Stahn et al., 2017).
3. **Measurement Site Physics (`MAX30205` Wrist Skin vs. Core):** Peripheral wrist skin temperature normally sits around `31.5–35.0 °C` and varies with vasoconstriction and suit/cabin environment. Learning the astronaut's own wrist skin distribution prevents false alarms while flagging sustained individual thermal shifts.

---

## 2. Eight-Stage Robust Baseline Learning Pipeline

### Stage 1 — 60-Second Activity-Pure Epoching
Raw 1 Hz `sensor_readings` for an astronaut are partitioned into non-overlapping 60-second UTC epochs. An epoch is valid for metric $m \in \{\text{hr}, \text{spo2}, \text{temp}\}$ if and only if:
* At least **`45` of `60` samples** carry `q == "GOOD"` and a finite value (`time_valid == True`).
* Fewer than **`20%`** of samples in the epoch are flagged `MOTION`.
* At least **`80%`** of samples in the epoch belong to the same activity group:
  * `REST` (`Activity == REST` or `UNKNOWN`) → `"rest"`
  * `LIGHT` (`Activity == LIGHT`) → `"light"`
  * `MODERATE` or `VIGOROUS` → `"active"`

The epoch summary observation $x_k$ is the **median** of the `GOOD` samples in epoch $k$.

### Stage 2 — Episode & Provenance Exclusion
To prevent pathological events or synthetic tests from corrupting the personal baseline:
* Epochs overlapping any open or `true_positive` alert episode or any `sos_events` window are excluded.
* Readings tagged `source == "simulator"` are **excluded** from real baselines (only permitted to form a separate baseline explicitly flagged `simulated = true`).

### Stage 3 — Outlier-Protected Incremental Updates (Modified Z-Score)
Whenever an approved baseline version $(\tilde{\mu}_0, \hat{\sigma}_0)$ already exists for `(metric, activity_group)`, candidate new epochs are screened using the **Iglewicz & Hoaglin (1993) modified z-score**:
$$M_k = \frac{|x_k - \tilde{\mu}_0|}{\max(\hat{\sigma}_0,\; \sigma_{\text{floor}})}$$
Any epoch with $M_k > 3.5$ is rejected from baseline updating and counted in `excluded_epochs`. **Abnormal readings therefore cannot silently redefine the astronaut's normal baseline.**

### Stage 4 — Robust Location, Scale, Percentiles & EWMA
Over the $N$ surviving epoch medians $\{x_1, \dots, x_N\}$ for each `(metric, activity_group)`:
* **Robust Center:** $\tilde{\mu} = \text{median}(x_1, \dots, x_N)$
* **Consistent Robust Scale (MAD):**
  $$\text{MAD} = \text{median}\big(|x_k - \tilde{\mu}|\big), \qquad \hat{\sigma} = 1.4826 \times \text{MAD}$$
  *(where $1.4826 = 1 / \Phi^{-1}(3/4)$ makes $\hat{\sigma}$ an unbiased consistent estimator of standard deviation under Gaussianity while achieving a 50% breakdown point against outliers; Leys et al., 2013).*
* **Scale Floors ($\sigma_{\text{floor}}$):** Applied during z-score evaluation (`3.0 bpm` for HR, `1.0 %` for SpO2, `0.20 °C` for skin temp) so ultra-tight resting variance never triggers nuisance alerts on `±1 bpm` quantization.
* **Empirical Intervals & Trend:** `p05`, `p95`, and an Exponentially Weighted Moving Average ($\text{EWMA}_k = \alpha x_k + (1-\alpha)\text{EWMA}_{k-1}$, $\alpha = 0.05$) are stored for dashboard trend visualization.

### Stage 5 — Maturity Progression & Confidence Scoring
* **`learning`:** `< 30` valid `"rest"` epochs (`~30 min`). Only configurable safety-net boundaries apply on the watch.
* **`provisional`:** `≥ 30` valid `"rest"` epochs. First personal baseline becomes active.
* **`established`:** `≥ 120` valid `"rest"` epochs (`≥ 2 hours` clean rest) collected across **`≥ 3` distinct monitoring sessions** and **`≥ 2` distinct UTC days**.
* **Confidence Score $\in [0, 1]$:**
  $$C = \min\!\left(1, \frac{N_{\text{rest}}}{480}\right) \cdot \sqrt{\min\!\left(1, \frac{D_{\text{days}}}{7}\right)} \cdot \left(1 - \frac{R_{\text{excluded}}}{2}\right)$$

### Stage 6 — Versioning, Diffing & Medical Officer Governance
Every recomputation writes an immutable `baseline_versions` row recording `version`, `status`, `training_duration_s`, `valid_observations`, `confidence`, and `diff_json` ($\Delta\text{center} / \hat{\sigma}_{\text{prev}}$ per metric/activity):
* **Auto-Approved:** The initial `provisional` baseline (so personalized alerting can start offline) and minor periodic updates where every metric shifts by `< 1.0` robust scale unit with no status transition.
* **Medical Officer Review Required (`review_status = "pending_review"`):** Any shift `≥ 1.0` robust scale unit or maturity transition (`provisional → established`). Only a user with role `medical_officer` can approve or reject (`POST /api/v1/baseline-versions/{id}/review`).
* **Retained Downlink Push:** Upon approval, `down/baseline` is published **retained** to the wearable's MQTT topic and cached in `LittleFS` for offline on-device execution.

---

## 3. Server-Side CUSUM Drift Surveillance

In addition to 1 Hz on-device alerting, `backend/app/baseline/cusum.py` runs a tabular two-sided **Page (1954) Cumulative Sum (CUSUM)** detector ($k = 0.5\sigma$, $h = 5.0\sigma$) across hourly resting-HR epoch medians to catch subtle multi-day cardiovascular deconditioning trends (`ALR-SRV-...`, level `AMBER`, rule `cusum_trend`) for Flight Surgeon review without altering wearable emergency thresholds.
