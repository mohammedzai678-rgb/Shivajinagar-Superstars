# Microgravity Physics, Physiological Adaptation & Inertial Sensing Research Synthesis

> **Engineering Focus:** Microgravity (`0 g`) simultaneously alters **human physiology** (abolishing hydrostatic fluid columns, antigravity muscle work, and thermal free convection) and **wearable sensor physics** (eliminating the `1 g` gravitational reference vector assumed by terrestrial accelerometer tilt and `ENMO` algorithms). HW-2 addresses both domains explicitly.

---

## 1. Physics of Gravitational Unloading on the Human Body

Every major physiological shift during orbital flight traces to setting gravitational acceleration $\mathbf{g} \to \mathbf{0}$ across three coupled physical mechanisms:

### 1.1 Elimination of Hydrostatic Pressure Columns ($\Delta P = \rho g h \to 0$)
In upright `1 g` posture, arterial pressure at the feet exceeds heart-level pressure by `~80–100 mmHg` while cranial arterial/venous pressures lie `~25–30 mmHg` below heart level. Entering `0 g` collapses $\rho g h$ to zero instantaneously:
- **Cephalad Fluid Redistribution:** Approximately `1.5–2.0 L` of lower-body blood and interstitial fluid shifts headward, distending central cardiac chambers, facial tissues, and cranial/ocular venous beds—contributing to Spaceflight-Associated Neuro-ocular Syndrome (SANS; Garrett-Bakelman et al., 2019, `10.1126/science.aau8650`; Patel et al., 2020, `10.1038/s41526-020-00124-6`).
- **Sustained High-Output / Low-Resistance Hemodynamics:** Even after early `10%–15%` plasma volume contraction, elimination of thoracic-wall weight lowers intrathoracic pressure, driving a chronic **35% increase in stroke volume**, **41% increase in cardiac output**, and **39% drop in systemic vascular resistance** over 3–6 month ISS increments (Norsk et al., 2015, `10.1113/jphysiol.2014.284869`; Hughson et al., 2018, `10.1038/nrcardio.2017.157`).
- **Baroreflex & Post-Landing Vulnerability:** Chronic absence of postural blood-pressure swings blunts carotid-cardiac baroreflex gain, diminished left ventricular mass if unexercised (`-9.1%` in 10 days; Perhonen et al., 2001, `10.1152/jappl.2001.91.2.645`), and triggers orthostatic tachycardia and vasoconstrictive failure upon return to gravity unless countered by vigorous in-flight exercise and landing fluid loading (Buckey et al., 1996, `10.1152/jappl.1996.81.1.7`; Fu et al., 2019, `10.1161/CIRCULATIONAHA.119.041050`).

### 1.2 Elimination of Antigravity Postural Muscle Work
On Earth, quiet standing, slow walking, and maintaining seated trunk posture require continuous tonic contraction of lower-limb and paraspinal antigravity musculature. On the ISS, effortless fingertip translation removes this background metabolic load:
- **Fraser et al. (2012, `10.3357/asem.3206.2012`)** demonstrated via 24-hour Holter ECG and multi-site actigraphy that non-exercise daytime heart rate on the ISS shifts downward toward resting levels, making deliberate daily countermeasure workouts the sole driver of high cardiovascular loading (Petersen et al., 2016, `10.1186/s13728-016-0050-4`).

### 1.3 Elimination of Buoyancy-Driven Thermal Convection
Setting $g = 0$ nullifies the Grashof and Rayleigh numbers governing natural free convection ($\text{Gr} \propto g \Delta T$), trapping warm humid boundary air around the skin and elevating resting core temperature (`~+1 °C` over 2.5 months) and exercise heat strain (Stahn et al., 2017, `10.1038/s41598-017-15560-w`).

---

## 2. Microgravity Physics of MEMS Inertial Sensors (`MPU-6050`)

A widespread failure mode in aerospace wearable prototypes is porting terrestrial smartphone/fitness inertial algorithms that silently assume $|\mathbf{a}_{\text{static}}| = 1.0\,g$.

Per the **TDK InvenSense `MPU-6050` Product Specification (2013)**, a MEMS proof-mass accelerometer measures **proper specific force**:

$$\mathbf{a}_{\text{meas}} = \mathbf{a}_{\text{kinematic}} - \mathbf{g}$$

- **On Earth (`1 g` at rest, $\mathbf{a}_{\text{kinematic}} = \mathbf{0}$):** $|\mathbf{a}_{\text{meas}}| = 1.0\,g$. Static pitch and roll angles ($\theta, \phi$) are uniquely determined from $\text{atan2}(a_x, \sqrt{a_y^2 + a_z^2})$ and $\text{atan2}(a_y, a_z)$, and standard **Euclidean Norm Minus One** (`ENMO`; van Hees et al., 2013, `10.1371/journal.pone.0061691`) subtracts a hard-coded `1.0 g`:
  $$\text{ENMO}_{1g} = \max\!\big(0,\; \sqrt{a_x^2 + a_y^2 + a_z^2} - 1.0\,g\big)$$
- **In Orbital Free-Fall (`0 g` at rest, $\mathbf{a}_{\text{kinematic}} = \mathbf{g}$):** $\mathbf{a}_{\text{meas}} \approx \mathbf{0}$ (aside from sub-millig sensor zero-g offset).
  1. **Undefined Accelerometer Tilt:** Pitch and roll formulas divide `0 / 0`, producing random noise angles!
  2. **Catastrophic Failure of Hard-Coded `1 g` ENMO:** Subtracting `1.0 g` when $|\mathbf{a}_{\text{meas}}| \in [0, 0.4\,g]$ clamps $\max(0, |\mathbf{a}| - 1\,g) \equiv 0$—blinding a standard terrestrial tracker to all `LIGHT` and `MODERATE` astronaut movement up to `1.0 g`! Same breakage occurs on the Moon (`0.16 g`) and Mars (`0.38 g`).

---

## 3. HW-2 Gravity-Agnostic Inertial Architecture

HW-2 solves both problems cleanly in `firmware/lib/hw2_core/` and [ALERT_ENGINE_SPEC.md](file:///c:/Users/moham/Desktop/starforge/protocol/ALERT_ENGINE_SPEC.md) (§5) + [HARDWARE_AUDIT.md](file:///c:/Users/moham/Desktop/starforge/docs/hardware/HARDWARE_AUDIT.md) (§7):

### 3.1 Gravity-Adaptive Dynamic Acceleration (`a_dyn`)
Instead of subtracting a hard-coded `1.0 g`, HW-2 tracks the local quasi-static specific-force norm $g_{\text{est}}(t)$ via a first-order low-pass filter ($\tau = 2\text{ s}$, motivated by Roberts, 1959; Mannini & Sabatini, 2010; van Hees et al., 2013) on the instantaneous vector magnitude $|\mathbf{a}(t)| = \sqrt{a_x^2 + a_y^2 + a_z^2}$:

$$g_{\text{est}}[k] = g_{\text{est}}[k-1] + \alpha_{\tau}\big(|\mathbf{a}[k]| - g_{\text{est}}[k-1]\big), \qquad a_{\text{dyn}}[k] = \big|\,|\mathbf{a}[k]| - g_{\text{est}}[k]\,\big|$$

**Universal Regime Validity:**
- **Earth Bench Validation (`1.0 g`):** $g_{\text{est}} \to 1.0\,g$ (automatically canceling small factory gain errors on the individual `MPU-6050` die), recovering standard terrestrial `ENMO`-like dynamic acceleration in `mg`.
- **ISS Orbital Microgravity (`0 g`):** $g_{\text{est}} \to 0\,g$ (automatically canceling MEMS zero-$g$ bias magnitude), yielding $a_{\text{dyn}} \approx |\mathbf{a}_{\text{kinematic}}|$ so every fingertip push-off, tool manipulation, and `ARED`/`CEVIS` exercise movement is measured without clipping!
- **Lunar (`0.16 g`) & Martian (`0.38 g`) Surface Operations:** $g_{\text{est}}$ converges seamlessly to `0.16 g` or `0.38 g` within seconds without firmware reconfiguration.

### 3.2 Gyroscope Stillness Fusion & Honest Orientation Flagging
1. **Rotational Stillness Verification:** In `0 g`, a free-floating limb rotating smoothly around its wrist joint may generate small linear translation $a_{\text{dyn}}$ while actively moving. HW-2 therefore requires **both** 2-second mean $a_{\text{dyn}} < 30\text{ mg}$ **and** 3-axis gyroscope magnitude $|\boldsymbol{\omega}| < 20\text{ dps}$ for `REST` (`< 10 dps` for post-impact stillness).
2. **Explicit `orientation_ref` Provenance:** When $g_{\text{est}} \ll 1\,g$, firmware sets `orientation_ref = "none"` and reports short-horizon gyroscope-integrated relative rotation rather than fabricated accelerometer pitch/roll (`HARDWARE_AUDIT.md` §7.1).
