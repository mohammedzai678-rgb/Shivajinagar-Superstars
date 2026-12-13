# HW-2 Aerospace Biomedical Knowledge Base

> **Disclaimer:** HW-2 ("Astronaut Vitals Wearable") is an academic and engineering **research prototype**, not a certified medical device. Sources in this knowledge base justify physiological context, sensor physics, signal-quality gating, and statistical baseline/alerting methodologies; **no clinical diagnostic thresholds are extracted from papers**, and each astronaut's operational reference distribution is learned longitudinally from their own quality-gated measurements.

## 1. Purpose and Role in HW-2

This directory houses the verified aerospace-biomedical, wearable-sensing, statistical-methodology, and hardware-specification corpus backing two subsystems of HW-2:

1. **Retrieval-Augmented Generation (RAG) Assistant (`ai/`):** Curated summary notes in `knowledge_base/documents/notes/*.md` (and legally downloadable open-access or public-domain source documents, when ingested locally) are chunked, embedded, and indexed in the vector store (Qdrant / local fallback). When the local Ollama assistant answers biomedical or hardware questions, it cites the **original source metadata** (flagged `via curated summary` when retrieved from our authored note files) alongside provenance-tagged `DataFact` telemetry values (`ai/interfaces.py`).
2. **Algorithm & Hardware Traceability (`protocol/ALERT_ENGINE_SPEC.md`, `docs/research/`):** Every statistical rule in the dual C++/Python alert and baseline engine—activity-stratified personal baselines, median and scaled Median Absolute Deviation (`1.4826 * MAD`), Iglewicz & Hoaglin modified z-score (`3.5`) outlier rejection, persistence/hysteresis state machines, EWMA/CUSUM drift tracking, PPG artefact gating (`UNRELIABLE`), ENMO-like microgravity-compatible accelerometry, and two-stage impact-plus-stillness fall detection—traces directly to verified entries in `research_sources.json`.

---

## 2. Directory Layout

```text
knowledge_base/
├── README.md                    # Governance, schema, copyright rules, ingestion workflow
├── research_sources.json        # Normative catalog of 48 verified sources across 12 categories
└── documents/
    └── notes/
        └── <source_id>.md       # Author-written curated summary note per verified source
```

Companion long-form technical syntheses and the formatted master bibliography reside in `docs/research/`:
- `RESEARCH_OVERVIEW.md`
- `SPACEFLIGHT_BIOMEDICAL_RESEARCH.md`
- `CARDIOVASCULAR_RESEARCH.md`
- `SPO2_RESEARCH.md`
- `THERMOREGULATION_RESEARCH.md`
- `MICROGRAVITY_RESEARCH.md`
- `EXERCISE_AND_ACTIVITY_RESEARCH.md`
- `SPACE_MEDICINE_PROTOCOLS.md`
- `RESEARCH_BIBLIOGRAPHY.md`

---

## 3. Normative Schema (`protocol/DATA_FORMATS.md`)

### 3.1 `research_sources.json` (§1)
- `schema_version`: integer (`1`).
- `generated`: ISO-8601 date (`YYYY-MM-DD`).
- `categories`: mapping of all **12 normative topic keys** (`spaceflight_cardiovascular`, `heart_rate_monitoring`, `spo2_monitoring`, `thermoregulation`, `microgravity_cardiovascular_adaptation`, `activity_exercise`, `sleep_circadian`, `long_duration_spaceflight`, `monitoring_technologies`, `space_medicine_emergency`, `radiation_health`, `sensor_reliability_signal_processing`) to human-readable labels.
- `sources`: array of source records containing `id`, `title`, `authors`, `year`, `publisher`, `doi`, `url`, `document_type`, `topics`, `key_findings`, `limitations`, `supports_features` (strictly constrained to the 16-item feature vocabulary in `protocol/DATA_FORMATS.md`), `access`, `license`, `download_url`, `verification_status`, `verified_by`, and `notes_file`.

### 3.2 Curated Summary Notes `documents/notes/<id>.md` (§2)
Each note starts with YAML front matter carrying `source_id`, `title`, `authors`, `year`, `publisher`, `doi`, `url`, `document_type: curated_summary`, `topics`, and `verification_status: verified`, followed by four required Markdown headings written in the team's own words (150–350 words, no copied full text):
1. `# Summary`
2. `# Key findings`
3. `# Relevance to HW-2`
4. `# Limitations`

---

## 4. Copyright, Licensing, and Legal Ingestion Rules

To ensure strict copyright compliance across academic journals, international standards bodies, government agencies, and semiconductor vendors:

1. **No Paywalled PDF Redistribution:** Subscription or closed-access articles (`access: "paywalled"` or `"abstract_only"`, `license: "publisher"`) **must have `download_url: null`**. Full-text PDFs of paywalled papers or copyrighted ISO/ASQC publications are never committed to the repository or automatically scraped.
2. **Permitted `download_url` Targets:** `download_url` is populated **only** when the document is legally downloadable and machine-processable without subscription barriers:
   - **U.S. Government public-domain works** (`license: "US-Gov-public-domain"`, e.g., NASA technical standards such as `NASA-STD-3001`, U.S. FDA guidance documents).
   - **Creative Commons open-access articles** (`license: "CC-BY-4.0"`, e.g., *npj Microgravity*, *npj Digital Medicine*, *PLoS Biology*, *PLoS ONE*, *Scientific Reports*, *Critical Care*, *Extreme Physiology & Medicine*, *Sensors*).
   - **Freely published manufacturer datasheets and open proceedings** (official Analog Devices/Maxim, Espressif, Diodes Inc., and TDK/InvenSense technical datasheets; open-access JMLR/NeurIPS proceedings).
3. **Original Synthesis in Curated Notes:** Every `documents/notes/<id>.md` file contains original analytical prose authored by the HW-2 team summarizing factual scientific findings, methodological implications, and limitations. During RAG retrieval, the AI orchestrator attributes factual claims to the underlying primary citation (`title`, `authors`, `year`, `doi`/`url`) and marks retrieval provenance as `via curated summary`.

---

## 5. Verification Standards

Every entry in `research_sources.json` must satisfy all four verification gates before `verification_status` may be set to `"verified"`:

1. **Primary Metadata Confirmation:** Exact title, ordered author list, publication year, journal/publisher name, and persistent identifier (DOI, official NASA/FDA standard number, or manufacturer document number) must be confirmed against PubMed/PMC, Crossref/DOI resolver pages, NASA Technical Standards / NTRS, or official semiconductor vendor portals.
2. **Zero Fabricated Citations or Thresholds:** Unverified preprints, hallucinated DOIs, or misattributed author lists are prohibited. If exact bibliographic metadata cannot be confirmed, the entry must be dropped rather than approximated.
3. **Methodological vs. Clinical Boundary:** Notes and `supports_features` mappings must clearly separate *methodological justification* (e.g., why robust median/MAD statistics resist sensor artefacts, or why peripheral wrist skin temperature diverges from core temperature) from *clinical diagnosis*.
4. **Balanced Scientific Critique:** Where published scientific debate or cohort size limitations exist (for example, small astronaut sample sizes `n = 4–13`, terrestrial vs. microgravity validation gaps, optical oximetry skin-pigmentation bias, or published statistical critiques of Apollo lunar astronaut cardiovascular mortality), those limitations must be explicitly recorded in both `research_sources.json` (`limitations`) and `# Limitations` in the note file.

---

## 6. How to Add New Documents

To add a new literature source or hardware specification to the knowledge base:

1. **Verify Bibliographic Metadata:** Confirm exact `title`, `authors` (`"Surname Initials"` format), `year`, `publisher`, `doi`, `url`, and open-access license via PubMed, DOI resolver, NASA NTRS, or the vendor's official documentation portal.
2. **Assign Identifier & Categories:** Choose a collision-free lowercase slug `<id>` (typically `<firstauthor><year><keyword>`, e.g., `hughson2018heart`). Map one or more of the 12 normative keys in `categories` to `topics`, and one or more of the 16 normative keys in `protocol/DATA_FORMATS.md` §1 to `supports_features`.
3. **Apply Legal Download Rules:** Set `download_url` **only** if the document is U.S. Gov public domain, CC-BY open access, or a freely distributed official vendor datasheet; otherwise set `download_url: null`.
4. **Author Curated Summary Note:** Create `knowledge_base/documents/notes/<id>.md` with matching YAML front matter (`document_type: curated_summary`, `verification_status: verified`) and 150–350 words of original synthesis across `# Summary`, `# Key findings`, `# Relevance to HW-2`, and `# Limitations`.
5. **Update Bibliography & Validate:** Add the formatted citation to `docs/research/RESEARCH_BIBLIOGRAPHY.md`, re-run schema and front-matter cross-validation (`python` check verifying JSON parse, category coverage, file existence, and YAML-to-JSON parity), and re-index the vector store via the AI ingestion pipeline.
