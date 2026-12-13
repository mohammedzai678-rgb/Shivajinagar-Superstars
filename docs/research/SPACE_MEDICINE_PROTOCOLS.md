# Space Medicine Protocols, Autonomous Alerting & AI Safety Research Synthesis

> **Regulatory & Operational Boundary:** HW-2 implements crew-autonomy, caution-and-warning triage, distress signaling, and offline knowledge-retrieval architectures inspired by **NASA-STD-3001 Volume 1 (Revision C, 2023)** and space emergency medicine literature (Summers et al., 2005; Patel et al., 2020). It is an academic **research prototype**—never a substitute for flight-surgeon care or certified clinical instrumentation.

---

## 1. NASA Crew Health Standards & Levels of Care (`NASA-STD-3001` Vol. 1)

**`NASA-STD-3001, Volume 1, Revision C` (2023)** establishes NASA's agency-wide human-system requirements for protecting astronaut health across mission profiles defined by five escalating **Levels of Care**:

- **Levels I–III (Short LEO / ISS-like with rapid evacuation & real-time telemetry):** Continuous ground Mission Control oversight (`< 2 s` comm latency), real-time flight surgeon consultation, and emergency vehicle return within hours.
- **Levels IV–V (Lunar Surface, Cis-Lunar Gateway, & Multi-Year Mars Transit/Surface):** Up to **22-minute one-way communication latency** (44-minute round-trip), multi-week solar-conjunction communication blackouts, strict mass/volume budgets, and **zero timely Earth evacuation** (Patel et al., 2020, `10.1038/s41526-020-00124-6`).

Across these exploration regimes, `NASA-STD-3001` and **Summers et al. (2005, `10.1016/j.annemergmed.2005.02.010`, *"Emergencies in space"*)** highlight four operational imperatives that shape HW-2:

1. **Autonomous Onboard Caution & Warning Triage:** Vital-sign monitoring and distress annunciation must function deterministically onboard the crewmember's hardware without depending on external network links.
2. **Signal Integrity Over False Reassurance:** In high-noise (`60–70 dBA` cabin fans), multi-module spacecraft where direct auscultation is impaired, a displaced or motion-corrupted sensor **must never render "Normal / Green"** (aligned with ISO 80601-2-61:2017 signal-inadequacy rules).
3. **Immediate Distress (`SOS`) & Bio-Snapshot Correlation:** Environmental emergencies—depressurization hypoxia, toxic ammonia/hydrazine leaks, pyrolysis smoke, electrical shock, or acute trauma—can incapacitate a lone astronaut in an isolated module within tens of seconds, requiring a tactile single-action SOS trigger coupled to the astronaut's latest reliable vital signs and offline retry persistence.
4. **Role-Based Medical Officer Governance:** Baseline shifts and sustained caution/warning episodes require structured audit trails and explicit review by the designated **Crew Medical Officer / Flight Surgeon** (`medical_officer` role) while protecting crew schedule and sleep hygiene (Barger et al., 2014).

---

## 2. HW-2 Caution, Warning, and Fault Architecture (`ALERT_ENGINE_SPEC.md`)

HW-2 maps aerospace human-factors caution-and-warning conventions onto four mutually exclusive, deterministic operational states evaluated identically at `1 Hz` in C++ (`firmware/lib/hw2_core/`) and Python (`backend/app/alerts/engine.py`):

| State | Aerospace Convention | Entry Criteria & Operational Semantics |
|---|---|---|
| **`GREEN`** | Nominal | Reliable (`q == GOOD`, fresh within `T_stale`) reading within personal activity-matched baseline (`d < 3.0`) and engineering safety-net bounds. |
| **`AMBER`** | Caution (Advisory / Prompt) | Sustained moderate personal-baseline deviation (`d >= 3.0` for `T_amber`, or `0.5 * T_amber` when corroborated by a second metric), safety-net caution band, prolonged daytime `inactivity` (`>= 30 min` outside sleep), or prolonged sensor degradation (`monitoring_degraded` after `T_degraded`). |
| **`RED`** | Warning (Immediate Action) | Sustained large personal-baseline deviation (`d >= 5.0` for `T_red`, halved under multi-sensor corroboration), safety-net warning band, un-resolved `AMBER` persisting `>= T_escalate` (`persistent_amber`: `10 min` HR/SpO2, `30 min` temp), unacknowledged `fall_suspected` countdown, or manual hardware/touch **`SOS`**. |
| **`UNRELIABLE`** | Sensor / Telemetry Fault | `x == null`, `q != GOOD` (`NO_CONTACT`, `SATURATED`, `LOW_PERFUSION`, `MOTION`, `DISCONNECTED`), or age `> T_stale`. **Never rendered green, never counted as normal.** Retains `held_level` ("last reliable") for operator context and resets accumulators cleanly after `T_unrel_reset`. |

### Statistical & Human-Factors Anti-Fatigue Mechanisms
Alarm fatigue is a documented clinical and aerospace hazard: operators exposed to frequent single-spike false alarms silence or ignore monitors during true emergencies. HW-2 prevents alarm chatter via five verified statistical layers:
1. **Quality Gating First:** Hardware optical/contact faults route to `UNRELIABLE` rather than false `RED` hypoxia/bradycardia (Allen, 2007; Zhang et al., 2015; Bent et al., 2020).
2. **Activity Conditioning:** Exercise tachycardia compares against `"active"` baselines rather than `"rest"` baselines (Fraser et al., 2012; Li et al., 2017; Petersen et al., 2016).
3. **50%-Breakdown Robust Statistics:** `center = median` and `scale = max(1.4826 * MAD, scale_floor)` resist outlier inflation (Leys et al., 2013), while `|z| > 3.5` modified z-score gating prevents abnormal episodes from creeping into nightly baseline updates (Iglewicz & Hoaglin, 1993).
4. **Sequential Persistence & Exit Hysteresis:** Inspired by sequential CUSUM inspection (Page, 1954), episodes require continuous persistence (`T_amber`, `T_red`) to trigger and must drop below `z_threshold - 0.5` (`hyst = 0.5`) continuously for `T_clear` (`60–120 s`) to step down, eliminating boundary oscillation under a single unified `alert_id`.
5. **Medical-Officer Baseline Versioning:** While initial `provisional` (`>= 30` rest epochs) baselines auto-activate monitoring, any subsequent baseline recomputation shifting `|Δcenter| > 1.0 scale` or changing maturity status queues for explicit `medical_officer` approval before pushing `down/baseline` to the wearable (`ALERT_ENGINE_SPEC.md` §6.7).

---

## 3. Safe Reinforcement Learning Boundary (`García & Fernández, 2015`)

Adaptive personalization of alert persistence or reminder timing is an active biomedical ML research topic, but **García & Fernández (2015, *JMLR* 16:1437–1480, *"A Comprehensive Survey on Safe Reinforcement Learning"*)** establish why naive online reinforcement learning is hazardous in life-safety monitoring:
- Unconstrained exploration ($\epsilon$-greedy or stochastic policy gradients) inevitably tests high-risk actions (such as lengthening `T_red` or raising `z_red`), creating asymmetric catastrophic risk (missed acute hypoxemia or incapacitation).
- Reward functions penalizing false alarms can be "gamed" by policies that suppress alerting altogether unless constrained within a **Constrained Markov Decision Process (CMDP)** and wrapped inside a **hard deterministic safety shield**.

**HW-2 Architectural Rule:**
- The live wearable C++ and backend Python alert engines are **100% deterministic, rule-verified state machines** (`protocol/test_vectors/alert_engine_vectors.json`) protected by invariant `safety_net` bounds.
- Any `rl_research` experiments (e.g., studying alarm-fatigue vs. detection-latency trade-offs across persistence multipliers) execute **strictly offline in a sandboxed simulation harness**—never modifying live crew alerting parameters autonomously.

---

## 4. Offline Provenance-Grounded RAG Assistant (`Lewis et al., 2020`)

To support autonomous onboard crew and medical-officer inquiries during deep-space communication blackouts (Patel et al., 2020) without cloud APIs, HW-2 deploys a local Retrieval-Augmented Generation architecture (**Lewis et al., 2020, *NeurIPS* 33:9459–9474**) running on local Ollama (`qwen2.5` / `qwen3.5`) + local Qdrant vector search with strict anti-hallucination guardrails (`ai/interfaces.py`):

1. **Zero LLM Arithmetic or Database Guessing:** The LLM never queries SQL directly and never estimates numbers from raw sensor streams. Deterministic backend queries compute exact `DataFact` and `SeriesSummary` objects tagged with `value`, `unit`, `quality`, `measured_at`, `source` (`sensor` vs. `simulator`), and `note` (e.g., `"skin temperature, not core"`).
2. **Verified Non-Parametric Literature Grounding:** Biomedical and hardware explanations retrieve exclusively from the 48 verified curated summaries in `knowledge_base/` (`SourceRef` carrying `title`, `authors`, `year`, `doi`, `url`, and `verification_status="verified"`, attributed `via curated summary`).
3. **Mandatory Non-Diagnostic Framing:** Every `AssistantAnswer` carries an explicit prototype disclaimer, distinguishes `UNRELIABLE` or `simulator` data from `GOOD` physical sensor readings, warns about known physical blind spots (such as two-LED SpO2 blindness to carbon monoxide during cabin smoke contingencies; Jubran, 2015; Summers et al., 2005), and never issues medical diagnoses or drug prescriptions.
