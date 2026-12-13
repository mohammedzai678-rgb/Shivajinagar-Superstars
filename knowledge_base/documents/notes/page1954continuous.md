---
source_id: page1954continuous
title: "Continuous inspection schemes"
authors: ["Page ES"]
year: 1954
publisher: "Biometrika"
doi: "10.1093/biomet/41.1-2.100"
url: "https://doi.org/10.1093/biomet/41.1-2.100"
document_type: curated_summary
topics: [sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Page introduced Cumulative Sum (CUSUM) continuous sequential inspection schemes for real-time process monitoring. Instead of triggering alarms on isolated single-point excursions—which forces an unfavorable trade-off between high false-alarm rates and insensitivity to sustained moderate shifts—Page formulated sequential accumulators that integrate continuous time/evidence above a target boundary and reset upon return to nominal ranges.

# Key findings

- Sequential evidence accumulation discriminates sustained step changes in process mean from transient single-sample measurement spikes.
- Resetting the accumulator when readings drop back into normal operating bounds bounds false-alarm frequency over multi-day continuous operation.
- Pairing separate onset and clearing rules prevents rapid chatter near decision boundaries.

# Relevance to HW-2

Provides the sequential-inspection foundation for HW-2's deterministic alert persistence and escalation timers (`amber_t`, `red_t`, `in_amber_t >= T_escalate`, and `clear_t >= T_clear` with `hyst = 0.5` z-unit exit hysteresis in `ALERT_ENGINE_SPEC.md` §2-§3), guaranteeing zero single-spike false alarms while escalating persistent moderate deviations (`persistent_amber`).

# Limitations

One-second physiological telemetry exhibits strong short-lag autocorrelation (`tau ~ 10-60 s`), so HW-2 sizes persistence windows (`20-120 s` onset, `600-1800 s` escalation) to match physiological decorrelation timescales rather than i.i.d. white noise.
