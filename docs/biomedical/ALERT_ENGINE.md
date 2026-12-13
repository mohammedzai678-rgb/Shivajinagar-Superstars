# HW-2 Tiered Alert Engine Methodology

**Implementations:**
* **On-Device C++17 (Authoritative Critical Path):** [hw2_alert_engine.cpp](file:///c:/Users/moham/Desktop/starforge/firmware/lib/hw2_core/src/hw2_alert_engine.cpp)
* **Base Station Python Reference Port:** [engine.py](file:///c:/Users/moham/Desktop/starforge/backend/app/alerts/engine.py)
* **Cross-Language Conformance Vectors:** [alert_engine_vectors.json](file:///c:/Users/moham/Desktop/starforge/protocol/test_vectors/alert_engine_vectors.json) (`12+` deterministic test scenarios)

---

## 1. Research Criteria vs. Clinically Validated Thresholds

> [!IMPORTANT]
> **Mandatory Methodological Distinction**  
> Every numeric parameter in HW-2 (`z_amber = 3.0`, `z_red = 5.0`, persistence timers `20 s`/`60 s`/`120 s`, and safety-net limits `HR < 40 | > 180 bpm`, `SpO2 < 88%`, `Skin Temp > 39.0 °C`) is a **configurable engineering default for an aerospace research prototype**.
>
> * **Research-Derived Methodology:** Peer-reviewed literature supports individualized robust z-scoring, activity conditioning, optical quality gating, and temporal persistence to reduce false alarms (Li et al., 2017; Leys et al., 2013; Allen, 2007).
> * **Not Clinical Diagnostic Cut-Offs:** None of these parameters constitutes a certified clinical diagnosis threshold, and none was fabricated from an academic paper as a medical rule. Mission medical officers can adjust safety-net limits per astronaut via `down/config`.

---

## 2. Four-State Per-Metric & Overall Model

| State | Visual Styling | Operational Meaning |
|---|---|---|
| **`GREEN` (Normal)** | Aerospace Green | Signal quality is `GOOD`, sample is fresh (`≤ T_stale`), and value lies within both the astronaut's activity-matched personal baseline and safety-net bounds. |
| **`AMBER` (Caution)** | Aerospace Amber | Sustained moderate deviation (`|z| ≥ 3.0` or amber safety-net) persisted across `T_amber` (`60 s` HR/SpO2, `120 s` skin temp), or system degradation (`monitoring_degraded`, `communication_lost`, `inactivity`, `low_battery`). |
| **`RED` (Warning)** | High-Contrast Red + Audible Tone | Severe deviation (`|z| ≥ 5.0` or red safety-net) persisted across `T_red` (`20 s` HR/SpO2, `60 s` skin temp), `AMBER` sustained `≥ T_escalate` (`10 min` HR/SpO2, `30 min` temp), or unacknowledged `fall_suspected`. |
| **`UNRELIABLE`** | Grey / Striped Badge *(Never Green)* | Measurement failed optical/thermal/freshness checks (`NO_CONTACT`, `LOW_PERFUSION`, `MOTION`, `IRREGULAR`, `SATURATED`, `DISCONNECTED`, `WARMUP`, `STALE`, `INVALID`). Held alert level remains visible as *"last reliable"*. |

**Overall Wearable Status Roll-Up:**
$$\text{overall} = \begin{cases} \text{RED} & \text{if any metric/system alert is RED} \\ \text{AMBER} & \text{else if any metric/system alert is AMBER} \\ \text{UNRELIABLE} & \text{else if any of HR, SpO2, Temp is UNRELIABLE} \\ \text{GREEN} & \text{otherwise (all 3 metrics GOOD and GREEN)} \end{cases}$$

---

## 3. State Machine, Temporal Persistence & Hysteresis

```mermaid
stateDiagram-v2
    [*] --> GREEN
    GREEN --> UNRELIABLE : q != GOOD or stale
    UNRELIABLE --> GREEN : q == GOOD (or timer reset >= T_unrel_reset)
    GREEN --> AMBER : cand >= AMBER for T_amber * k
    GREEN --> RED : cand == RED for T_red * k
    AMBER --> RED : cand == RED for T_red * k OR in_amber >= T_escalate
    AMBER --> GREEN : d < (z_amber - 0.5) & net < AMBER for T_clear
    RED --> AMBER : d < (z_red - 0.5) & net < RED for T_clear
```

### Anti-Oscillation & Safety Mechanisms
1. **Directional Scoring:** HR and wrist skin temperature use two-sided robust z-scores ($d = |z|$); SpO2 uses one-sided low-desaturation scoring ($d = \max(0, -z)$) because normoxic `99%–100%` above a `97%` median is not hypoxemia.
2. **Exit Hysteresis (`hyst = 0.5`):** Stepping down from `AMBER → GREEN` requires $d < 2.5$ continuously for `T_clear` (`60 s` HR/SpO2, `120 s` temp); stepping down from `RED → AMBER` requires $d < 4.5$ continuously for `T_clear`.
3. **Order-Independent Multi-Sensor Agreement (`k = 0.5`):** When `≥ 2` physiological sensors simultaneously exhibit `cand ≥ AMBER` (evaluated using the previous 1-second tick's candidate states so evaluation order `hr, spo2, temp` never alters results), persistence timers halve (`T_red: 20 s → 10 s`, `T_amber: 60 s → 30 s`) to accelerate genuine multi-system compromise detection.
4. **Movement Never Suppresses Genuine Emergencies:**
   * During physical activity (`LIGHT`, `MODERATE`, `VIGOROUS`), if optical contact remains `GOOD`, readings are evaluated against the **activity-matched baseline** *and* the **global safety-net** (`HR > 180`, `HR < 40`, `SpO2 < 88%`).
   * If vigorous movement corrupts PPG into `Quality::MOTION` (`UNRELIABLE`) continuously while monitoring (`≥ 120 s`), the engine raises an explicit `AMBER` `monitoring_degraded` system alert rather than staying silent, and inertial fall/impact + SOS triggers continue operating independently of PPG quality.
5. **Episode-Based Alert Tracking:** One `alert_id` spans an entire excursion from leaving `GREEN` until returning to `GREEN`, logging `raised`, `escalated`, `deescalated`, and `resolved` events without flooding Mission Control with duplicate alert rows every second.
