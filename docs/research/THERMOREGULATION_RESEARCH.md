# Thermoregulation & Wrist Skin Thermometry Research Synthesis

> **Crucial Measurand Distinction:** HW-2's `MAX30205` sensor measures **local peripheral wrist skin temperature** (`site: "skin"`, typical normothermic range `~28–36 °C`), **never** internal core body temperature (`~36.5–37.8 °C`). Applying terrestrial clinical oral/core fever thresholds (such as `37.5 °C` or `38.0 °C`) as normal wrist baselines—or attempting to reconstruct core temperature via a fixed additive offset—is physiologically invalid (Kräuchi & Wirz-Justice, 1994; Taylor et al., 2014).

---

## 1. Human Thermoregulation in Microgravity ("Space Fever")

On Earth (`1 g`), metabolic heat dissipated at the skin surface warms the adjacent air layer, decreasing its density so warm humid air rises via **natural buoyancy-driven free convection** and is continuously replaced by cooler, drier ambient air. Simultaneously, excess sweat drips away under gravity once droplet mass overcomes surface tension.

In microgravity (`0 g`), both heat-rejection mechanisms break down fundamentally:
1. **Abolition of Free Convection:** Without buoyancy forces ($\rho g \beta \Delta T = 0$ when $g = 0$), a stagnant, warm, moisture-saturated air boundary layer clings to the astronaut's skin unless actively stripped away by forced-air cabin ventilation fans (Stahn et al., 2017, `10.1038/s41598-017-15560-w`).
2. **Impaired Sweat Evaporation:** Perspiration does not drip; instead, it coalesces into thick liquid sheets over the skin surface that reduce evaporative cooling efficiency per gram of secreted sweat.

### Empirical ISS Findings (`Stahn et al., 2017`)
Monitoring 11 astronauts before, throughout, and after 6-month International Space Station missions using non-invasive dual-sensor forehead heat-flux thermometry, **Stahn et al. (2017, `10.1038/s41598-017-15560-w`)** reported three landmark findings:
- **Progressive Resting Shift ("Space Fever"):** Resting core body temperature did not jump immediately upon orbital entry; instead, it rose gradually over the first `~2.5 months` (`~75 days`) of flight until stabilizing roughly **`+1.0 °C` above pre-flight terrestrial baseline** (approaching `~38.0 °C` at rest), returning slowly after landing.
- **Steep Exercise Hyperthermia:** During submaximal cycle-ergometer countermeasure tests in orbit, core body temperature rose substantially faster and frequently exceeded **`39.0–40.0 °C`**, demonstrating severe heat-storage strain during vigorous spaceflight workouts.
- **Inflammatory & Fluid Coupling:** The gradual resting upward drift correlated significantly with circulating interleukin-1 receptor antagonist (`IL-1ra`) concentrations, linking spaceflight thermoregulation to persistent low-grade systemic immune activation (Afshinnekoo et al., 2020) alongside impaired convective heat loss.

---

## 2. Distal Wrist Skin vs. Core Temperature Physiology

Understanding why a wrist-worn wearable cannot treat wrist skin temperature as a constant-offset proxy for core temperature requires distinguishing **thermal core** homeostasis from **distal shell** vasomotion:

### 2.1 Circadian Phase Inversion (`Kräuchi & Wirz-Justice, 1994`)
Under rigorous constant-routine unmasking protocols eliminating posture, meal, and activity confounders, **Kräuchi & Wirz-Justice (1994, `10.1152/ajpregu.1994.267.3.R819`)** proved that distal extremity skin temperature (hands, wrists, feet—rich in sympathetic arteriovenous anastomoses, AVAs) oscillates **`~180°` out of phase with core rectal temperature**:
- **Evening Sleep Onset:** Sympathetic vasoconstrictor withdrawal dilates wrist/hand AVAs, driving **wrist skin temperature up by `+1.0` to `+3.0 °C`** so internal heat dumps to the environment and **core temperature drops** to initiate sleep.
- **Morning Awakening & Acute Stress:** Sympathetic activation constricts distal AVAs to conserve or build internal heat, causing **wrist skin temperature to drop** even while **core temperature rises** (including during the early chills/vasoconstrictive phase of febrile illness or orthostatic stress).

### 2.2 Metrological Constraints of Single-Site Contact Skin Sensors (`Taylor et al., 2014`)
**Taylor, Tipton, & Kenny (2014, `10.1016/j.jtherbio.2014.10.006`)** established critical measurement principles for cutaneous thermometry:
- Local skin temperature represents a dynamic boundary equilibrium among dermal blood perfusion, deep-tissue conduction, strap thermal resistance ("microclimate insulation"), and convective/evaporative exchange with cabin air or spacesuit Liquid Cooling and Ventilation Garments (LCVGs).
- Single-site peripheral skin sensors exhibit wide healthy diurnal variance (`~28–36 °C`, standard deviations `3×–5×` wider than core temperature's `~0.2–0.3 °C` stability) and require `2–3 minutes` of contact thermal equilibration after donning.
- Validating a contact skin sensor requires placing a calibrated reference surface thermistor **adjacent (`<= 15 mm`) on the same skin site under identical backing insulation**—never comparing raw wrist skin °C directly against an oral or tympanic thermometer.

### 2.3 Longitudinal Utility of Wrist Skin Temperature
Despite diverging from absolute core temperature, continuous wrist skin temperature carries high longitudinal value when evaluated **against the wearer's own activity- and circadian-matched personal baseline**:
- **Li et al. (2017, `10.1371/journal.pbio.2001402`)** showed that sustained elevation of wrist skin temperature paired with elevated resting heart rate reliably flagged presymptomatic inflammatory episodes in longitudinal wearable cohorts.
- **Flynn-Evans et al. (2016, `10.1038/npjmgrav.2015.19`)** successfully tracked endogenous circadian misalignment across 3,248 astronaut-days on the ISS using continuous peripheral skin temperature paired with wrist actigraphy.

---

## 3. `MAX30205` Hardware Characteristics & HW-2 Engineering Design

Per the **Analog Devices / Maxim Integrated `MAX30205` Datasheet (2016)**:
- **Resolution & IC Accuracy:** 16-bit two's-complement temperature register (`0.00390625 °C / LSB`), achieving `±0.1 °C` maximum IC error across `37.0–39.0 °C` and `±0.25 °C` across `15–45 °C` (`I2C-A`, auto-scanned `0x48–0x4F`).
- **Thermal Coupling & Self-Heating Isolation:** Die accuracy reflects skin temperature only when the exposed thermal pad makes low-resistance contact with the wrist and is thermally isolated from self-heating `ESP32-WROOM-32` Wi-Fi bursts (`~200 mA`) and `MAX30102` LED dissipation; using `MAX30205` one-shot shutdown conversions (`< 5 µA` average at `1 Hz`) eliminates sensor self-heating.

### Direct Traceability to `protocol/ALERT_ENGINE_SPEC.md` & `VALIDATION_PROTOCOL.md`

| Design Parameter / Rule | Value in HW-2 | Scientific & Engineering Justification |
|---|---|---|
| Deviation Direction | **Two-sided** (`\|z\|`) | Captures both abnormal cutaneous warming (heat strain / sustained inflammatory vasodilation; Stahn et al., 2017; Li et al., 2017) and severe cooling/vasoconstriction or off-wrist drops (Kräuchi & Wirz-Justice, 1994). |
| `scale_floor` | **`0.20 °C`** | Exceeds `MAX30205` `±0.1 °C` quantization/accuracy floor while reflecting natural resting wrist-skin epoch stability (`ALERT_ENGINE_SPEC.md` §2). |
| Persistence & Escalation Timers | `T_amber = 120 s`, `T_red = 60 s`, `T_escalate = 1800 s`, `T_clear = 120 s` | Thermal mass and cutaneous vasomotion evolve more slowly than beat-to-beat HR/SpO2 (`2×–3×` longer persistence prevents drafts or sleeve shifts from triggering chatter). |
| Freshness & Degraded Timers | `T_stale = 30 s`, `T_degraded = 300 s` | Matched to slower thermal time constants (`50 ms` one-shot conversion polled at `1 Hz`). |
| Skin Safety-Net Ceilings | `AMBER > 37.5 °C`, `RED > 39.0 °C` (skin!) | When wrist *skin* reaches `> 37.5–39.0 °C`, core-to-skin thermal gradient has collapsed, indicating severe heat storage or environmental thermal hazard (Stahn et al., 2017; Taylor et al., 2014). |
| Multi-Sensor Corroboration | `k = 0.5` when paired with `hr` or `spo2 >= AMBER` | Mirrors Li et al. (2017): simultaneous resting tachycardia + wrist skin elevation accelerates alerting while preserving single-channel specificity. |
| Provenance & Bench Validation | `note="skin temperature, not core"`, `>= 180 s` equilibration, `MAE <= 0.25 °C` vs. adjacent NIST thermistor | Enforces strict metrological honesty (`ai/interfaces.py`, [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md)). |
