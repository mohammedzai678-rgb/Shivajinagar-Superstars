# HW-2 Alert Engine & Baseline Specification (Normative) — v1

The real-time alert engine is implemented **twice with identical semantics**:

* C++ — `firmware/lib/hw2_core/` (authoritative, runs on the wearable, critical path)
* Python — `backend/app/alerts/engine.py` (reference port used by the simulator, replay
  tools and test-vector generation)

Both MUST pass the shared vectors in `protocol/test_vectors/alert_engine_vectors.json`.
Nothing in this file depends on Ollama, the network, or the backend being reachable.

> **Clinical status:** every numeric parameter below is a *configurable engineering
> default* chosen for a research prototype. None is a clinically validated threshold and
> none is taken from a paper as a diagnostic cut-off. Literature is used only to justify
> the *method* (personal baselines, robust statistics, persistence, artefact gating).

## 1. Inputs (evaluated once per second, `dt = 1 s`)

For each metric `m ∈ {hr, spo2, temp}` at tick time `t` (seconds):

* `x` — 1-second value (float) or `null`
* `q` — Quality enum (PROTOCOL.md §5)
* `a` — Activity enum
* `t_last_valid[m]` — time of last tick where `q == GOOD` and `x != null`

Activity → baseline group: `REST → "rest"`, `LIGHT → "light"`, `MODERATE|VIGOROUS → "active"`,
`UNKNOWN → "rest"`.

## 2. Parameters (defaults)

| Name | hr | spo2 | temp | Meaning |
|---|---|---|---|---|
| direction | two-sided | low-only | two-sided | which deviations count |
| `scale_floor` | 3.0 bpm | 1.0 % | 0.20 °C | minimum robust SD used in z |
| `z_amber` | 3.0 | 3.0 | 3.0 | robust-z for AMBER candidate |
| `z_red` | 5.0 | 5.0 | 5.0 | robust-z for RED candidate |
| `hyst` | 0.5 | 0.5 | 0.5 | z hysteresis on exit |
| `T_amber` | 60 s | 60 s | 120 s | persistence to enter AMBER |
| `T_red` | 20 s | 20 s | 60 s | persistence to enter RED |
| `T_escalate` | 600 s | 600 s | 1800 s | continuous AMBER → RED (`persistent_amber`) |
| `T_clear` | 60 s | 60 s | 120 s | persistence to step down one level |
| `T_stale` | 10 s | 10 s | 30 s | freshness window |
| `T_unrel_reset` | 30 s | 30 s | 60 s | continuous unreliability that resets timers |
| `T_degraded` | 120 s | 120 s | 300 s | continuous unreliability while monitoring → `monitoring_degraded` AMBER system alert |

Safety-net limits come from `down/config.safety_net` (PROTOCOL.md §6.10); defaults:
hr red `<40 | >180`, hr amber `<45 | >150`; spo2 red `<88`, amber `<92`;
temp (skin) amber `>37.5`, red `>39.0`. Safety-net limits apply to every activity.

## 3. Per-tick algorithm for metric m

```
reliable = (x != null) and (q == GOOD) and (t - t_last_valid <= T_stale)   # t_last_valid updated first if GOOD
if not reliable:
    unrel_time += dt
    output_state = UNRELIABLE (reason = q, or STALE if q == GOOD but stale)
    held_level stays as level                       # remembered, displayed as "last reliable"
    if unrel_time >= T_unrel_reset: amber_t = red_t = clear_t = 0; level = GREEN (held_level kept for display)
    if monitoring and unrel_time >= T_degraded and not degraded_raised: emit system alert (AMBER, rule=monitoring_degraded); degraded_raised = true
    return
unrel_time = 0; if degraded_raised: emit resolved for monitoring_degraded; degraded_raised = false

baseline = B[m][group(a)]                           # may be null
if baseline: s = max(baseline.scale, scale_floor); z = (x - baseline.center) / s
             d = |z| (two-sided) or max(0, -z) (low-only)
else:        z = null; d = 0

net = safety_net_level(m, x)                        # GREEN / AMBER / RED
cand = max(net, RED if d >= z_red else AMBER if d >= z_amber else GREEN)
rule = "safety_net" if net == cand and net != GREEN else "baseline_deviation"

# multi-sensor agreement: count metrics (computed in the same tick, previous-tick cand for order independence)
k = 0.5 if (number of OTHER metrics whose previous-tick cand >= AMBER) >= 1 and cand >= AMBER else 1.0

amber_t = amber_t + dt if cand >= AMBER else 0
red_t   = red_t   + dt if cand == RED   else 0

if level == GREEN:
    if red_t >= T_red*k:       level = RED   (kind=raised, rule = rule or "multi_sensor" if k<1)
    elif amber_t >= T_amber*k: level = AMBER (kind=raised)
elif level == AMBER:
    in_amber_t += dt
    if red_t >= T_red*k:            level = RED (kind=escalated)
    elif in_amber_t >= T_escalate:  level = RED (kind=escalated, rule=persistent_amber)
    else:
        exiting = (d < z_amber - hyst) and net < AMBER
        clear_t = clear_t + dt if exiting else 0
        if clear_t >= T_clear: level = GREEN (kind=resolved)
elif level == RED:
    exiting = (d < z_red - hyst) and net < RED
    clear_t = clear_t + dt if exiting else 0
    if clear_t >= T_clear: level = AMBER (kind=deescalated)
On every level change: reset clear_t = 0; in_amber_t = 0 when entering AMBER.
output_state = level
```

**Alert episodes:** one `alert_id` identifies an episode from leaving GREEN until returning
to GREEN. Events for the same episode reuse the id with `kind` = `raised` (GREEN→AMBER/RED),
`escalated` (AMBER→RED), `deescalated` (RED→AMBER), `resolved` (→GREEN). Entering
UNRELIABLE does not close an episode; the timer reset after `T_unrel_reset` closes it with
`kind=resolved`, `reason="reset: signal unreliable"`.

Timer comparisons use `>=`. Ticks are processed in metric order `hr, spo2, temp`; the
multi-sensor rule uses the *previous tick's* candidate levels of the other metrics so the
result is independent of processing order.

## 4. Overall status

`overall = RED` if any metric RED; else `AMBER` if any AMBER (including system alerts);
else `UNRELIABLE` if any of hr/spo2/temp is UNRELIABLE; else `GREEN`.
UNRELIABLE is never rendered green and never counted as a normal reading.

## 5. Motion rules (independent of PPG quality — never suppressed by movement)

* Dynamic acceleration `a_dyn = | |a| − g_est |` where `g_est` is a 1st-order low-pass of |a|
  (τ = 2 s). In microgravity `g_est → 0` and `a_dyn ≈ |a|`; rules remain valid.
* Activity from ENMO-like mean of `a_dyn` over 2 s (mg): `REST < 30`, `LIGHT < 100`,
  `MODERATE < 300`, `VIGOROUS ≥ 300`, AND gyro magnitude mean < 20 dps for REST.
* **Impact**: any sample with |a| ≥ 3.0 g (configurable). An impact alone produces NO alert.
* **Fall suspected**: impact followed (within 2 s) by stillness (`a_dyn` 2-s mean < 30 mg and
  gyro < 10 dps) lasting ≥ 20 s → watch shows "ARE YOU OK?" with 30 s countdown. Any touch or
  button press cancels (logged as `fall_prompt_dismissed`). No response → RED system alert
  `rule=fall_suspected`. Thresholds are configurable.
* **Inactivity**: stillness ≥ 30 min while monitoring and not in a scheduled sleep window →
  AMBER caution `rule=inactivity` (prompt only).

## 6. Personal baseline learning (backend, `backend/app/baseline/`)

1. **Epoching**: readings are grouped in 60-s epochs per astronaut. An epoch is *valid* for
   metric m if ≥ 45 of its 1-s readings have `q == GOOD` and the epoch activity is uniform
   (≥ 80 % same activity group). Epoch value = median of GOOD readings.
2. **Exclusions**: epochs overlapping an open/true-positive alert, an SOS, `MOTION`-heavy
   periods (≥ 20 % MOTION quality), or a `source="simulator"` reading are excluded from
   *established* baselines (simulator data may only build a baseline flagged `simulated=true`).
3. **Statistics per (metric, activity group)**: `center = median`, `scale = 1.4826·MAD`,
   `p05`, `p95`, `n_epochs`, `ewma` (α = 0.05 on epoch medians, for trend display only).
4. **Outlier protection on update**: when a current approved version exists, new epochs with
   `|x − center| / max(scale, floor) > 3.5` (modified z-score, Iglewicz & Hoaglin) are excluded
   from the update — abnormal readings cannot redefine the baseline.
5. **Status**: `learning` (< 30 valid rest epochs) → `provisional` (≥ 30 rest epochs) →
   `established` (≥ 120 rest epochs across ≥ 3 sessions and ≥ 2 distinct UTC days).
   Defaults configurable.
6. **Confidence** ∈ [0,1] = `min(1, n_rest/480) · min(1, days/7)^0.5 · (1 − excluded_ratio/2)`.
7. **Versioning & review**: each recompute creates `baseline_versions` row with stats, diff
   vs. previous approved version (`Δcenter` in scale units). The first provisional version is
   auto-approved (so alerts can start). Subsequent versions whose any `|Δcenter| > 1.0 scale`
   or status change require `medical_officer` approval; otherwise auto-approved and logged.
   Only approved versions are pushed to the device (`down/baseline`).
8. **Schedule**: nightly recompute (configurable) + manual trigger.

Before a baseline exists, only safety-net limits apply and the UI shows
"Baseline: learning (n valid epochs, duration)".
