---
source_id: fda2013pulseox
title: "Pulse Oximeters - Premarket Notification Submissions [510(k)s]: Guidance for Industry and Food and Drug Administration Staff"
authors: ["U.S. Food and Drug Administration"]
year: 2013
publisher: "U.S. Department of Health and Human Services / FDA CDRH"
doi: null
url: "https://www.fda.gov/regulatory-information/search-fda-guidance-documents/pulse-oximeters-premarket-notification-submissions-510ks-guidance-industry-and-food-and-drug"
document_type: curated_summary
topics: [spo2_monitoring, monitoring_technologies, sensor_reliability_signal_processing]
verification_status: verified
---
# Summary

This U.S. FDA Center for Devices and Radiological Health guidance specifies premarket testing, accuracy benchmarks, labeling, and clinical validation expectations for pulse oximeter 510(k) submissions. It details `Arms` calculation over `70-100% SaO2` desaturation plateaus (`<= 3.0%` transmittance, `<= 3.5%` reflectance), motion and low-perfusion claims testing, biocompatibility, and demographic representation including skin pigmentation.

# Key findings

- Reflectance pulse oximeters carry a distinct `Arms <= 3.5%` engineering benchmark reflecting their lower signal-to-noise ratio relative to fingertip transmittance probes (`<= 3.0%`).
- Any claim of motion tolerance or low-perfusion accuracy requires separate controlled perturbation trials rather than resting accuracy extrapolation.
- Devices lacking controlled clinical co-oximetry calibration must clearly disclose their non-diagnostic status.

# Relevance to HW-2

HW-2 references FDA 2013 guidance in [VALIDATION_PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/docs/biomedical/VALIDATION_PROTOCOL.md) to contextualize its `RMSE <= 3.5%` normoxic post-offset prototype engineering benchmark, structure separate motion (`C2`) and low-perfusion/contact (`C3`) test conditions, and enforce non-medical-device disclaimers across UI and AI responses.

# Limitations

Subsequent real-world ICU audits (Sjoding et al., 2020) showed that the 2013 guidance's small minimum quota for dark-skinned volunteers was insufficient to eliminate melanin-related SpO2 overestimation, prompting ongoing FDA re-evaluation.
