---
source_id: summers2005emergencies
title: "Emergencies in space"
authors: ["Summers RL", "Johnston SL", "Marshburn TH", "Williams DR"]
year: 2005
publisher: "Annals of Emergency Medicine"
doi: "10.1016/j.annemergmed.2005.02.010"
url: "https://doi.org/10.1016/j.annemergmed.2005.02.010"
document_type: curated_summary
topics: [space_medicine_emergency, spaceflight_cardiovascular, spo2_monitoring]
verification_status: verified
---
# Summary

Summers, Johnston, and physician-astronauts Marshburn and Williams review acute medical emergencies in human spaceflight, covering cabin depressurization, toxic chemical/smoke exposure, EVA decompression sickness, mechanical trauma, arrhythmias, and microgravity resuscitation mechanics. Because high ambient cabin fan noise (~60-70 dBA) impairs stethoscope auscultation and crewmembers work across separate modules, reliable electronic vital monitoring and immediate distress signaling are paramount.

# Key findings

- Environmental contingencies (depressurization hypoxia, toxic atmosphere leaks, electrical fires) can incapacitate an isolated crewmember rapidly within a multi-module station.
- Ambient spacecraft noise and microgravity mechanics make automated visual/audible vital trend monitors and hands-free distress triggers vital during stabilization.
- Onboard checklist/protocol guidance must remain concise, calm, and actionable by non-physician Crew Medical Officers.

# Relevance to HW-2

Directly informs HW-2's hardware `SOS` button (`GPIO13` debounced interrupt + touch confirmation, latched locally and retried over MQTT QoS 1 until acknowledged by Mission Control / Medical Officer with astronaut bio-snapshot attached), `fall_suspected` incapacitation check, and calm non-diagnostic emergency-procedure summaries in RAG.

# Limitations

Two-wavelength `MAX30102` pulse oximetry cannot detect carbon monoxide or cyanide toxicity during cabin fire emergencies (Jubran, 2015), a caveat explicitly documented in HW-2's space-medicine protocols.
