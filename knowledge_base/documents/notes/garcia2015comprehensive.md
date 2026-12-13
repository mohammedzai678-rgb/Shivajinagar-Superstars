---
source_id: garcia2015comprehensive
title: "A Comprehensive Survey on Safe Reinforcement Learning"
authors: ["Garcia J", "Fernandez F"]
year: 2015
publisher: "Journal of Machine Learning Research"
doi: null
url: "https://jmlr.org/papers/v16/garcia15a.html"
document_type: curated_summary
topics: [sensor_reliability_signal_processing, space_medicine_emergency]
verification_status: verified
---
# Summary

Garcia and Fernandez provide the definitive survey of Safe Reinforcement Learning, organizing methods that enforce safety constraints during learning and deployment in high-consequence environments. They prove why standard expected-return maximization and random `epsilon`-greedy exploration are unacceptable in safety-critical systems, detailing Constrained Markov Decision Processes (CMDPs), risk-sensitive objectives, offline batch learning, and hard external safety shields.

# Key findings

- Online random exploration on live human health alerts is inherently unsafe because suppressing a true critical alert even once carries catastrophic asymmetric cost.
- Hard deterministic safety shields (invariant physiological safety-net bounds that no learned policy may override) guarantee bounded worst-case behavior.
- Policy optimization for alarm-fatigue reduction must train and evaluate strictly offline against labeled simulation/replay trajectories with human sign-off.

# Relevance to HW-2

Establishes the strict architectural boundary for HW-2's optional `rl_research` module: the critical-path C++/Python alert engine is **100% deterministic** (`ALERT_ENGINE_SPEC.md`) with immutable `safety_net` floors/ceilings, while any adaptive persistence/threshold RL policy runs strictly offline in a sandboxed research simulator—never mutating live wearable alarm rules autonomously.

# Limitations

Simulated physiological trajectories only approximate real astronaut edge cases, reinforcing why learned policies in HW-2 remain advisory research artifacts rather than autonomous flight-control loops.
