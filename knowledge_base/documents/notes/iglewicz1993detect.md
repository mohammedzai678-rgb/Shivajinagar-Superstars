---
source_id: iglewicz1993detect
title: "How to Detect and Handle Outliers (ASQC Basic References in Quality Control, Vol. 16)"
authors: ["Iglewicz B", "Hoaglin DC"]
year: 1993
publisher: "ASQC Quality Press"
doi: null
url: "https://asq.org/quality-press"
document_type: curated_summary
topics: [sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

Iglewicz and Hoaglin's statistical quality-control monograph provides rigorous theoretical and simulation-backed rules for detecting and handling outliers in sequential measurement systems. In particular, they formalize the modified z-score `M_i = 0.6745 * (x_i - x_tilde) / MAD`—identical to dividing by `1.4826 * MAD`—and calibrate the widely adopted `|M_i| > 3.5` criterion for flagging and excluding anomalous observations during baseline estimation.

# Key findings

- Note that `0.6745 = 1 / 1.4826`, so Iglewicz & Hoaglin's `|M_i| > 3.5` is algebraically identical to `|x - center| / (1.4826 * MAD) > 3.5`.
- Gating sequential parameter updates at `|M_i| > 3.5` prevents unlabelled pathology or residual sensor artifacts from pulling a rolling baseline toward abnormal states.
- Separating reference-distribution hygiene from operational alarm persistence prevents baseline 'creep' during prolonged illness.

# Relevance to HW-2

Explicitly cited in `protocol/ALERT_ENGINE_SPEC.md` §6.4 ('Outlier protection on update'): once an approved personal baseline exists, incoming 60-second epochs with `|x - center| / max(scale, floor) > 3.5` are excluded from nightly baseline recomputation so sustained tachycardia, fever, or hypoxemia can never redefine the astronaut's normal baseline.

# Limitations

If an astronaut undergoes a genuine, healthy permanent shift exceeding `3.5` scale units (e.g., major fitness remodeling), automated updates will reject the new regime until reviewed or re-baselined by the medical officer.
