---
source_id: lewis2020rag
title: "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks"
authors: ["Lewis P", "Perez E", "Piktus A", "Petroni F", "Karpukhin V", "Goyal N", "Kuttler H", "Lewis M", "Yih WT", "Rocktaschel T", "Riedel S", "Kiela D"]
year: 2020
publisher: "Advances in Neural Information Processing Systems (NeurIPS 33)"
doi: null
url: "https://proceedings.neurips.cc/paper/2020/hash/6b493230205f78311bcdee247938046b-Abstract.html"
document_type: curated_summary
topics: [monitoring_technologies, space_medicine_emergency]
verification_status: verified
---
# Summary

Lewis et al. introduced Retrieval-Augmented Generation (RAG), coupling a dense vector retriever over an external non-parametric document memory with a conditional language generator. Across knowledge-intensive question-answering benchmarks, conditioning generation on retrieved passages outperformed pure parametric models in factuality, reduced fabricated claims, enabled direct source attribution, and allowed hot-swapping verified knowledge corpora without weight retraining.

# Key findings

- Small-to-medium local LLMs grounded on dense vector retrieval deliver high factual accuracy when restricted to verified domain passages.
- Explicit document provenance lets human operators verify every cited claim against primary literature.
- Non-parametric index updates decouple biomedical knowledge governance from LLM model weights.

# Relevance to HW-2

Forms the architectural foundation of HW-2's local offline `ai/` assistant: curated notes from `knowledge_base/` are embedded into local Qdrant (`SourceRef` citations with `verification_status: 'verified'`), paired with structured `DataFact` telemetry objects (`ai/interfaces.py`) so the small local Ollama model (`qwen2.5` / `qwen3.5`) never hallucinates sensor values or fake papers.

# Limitations

Standard text-only RAG is insufficient for arithmetic over raw 1 Hz time series; HW-2 therefore computes all numeric aggregates deterministically in SQL/Python (`SeriesSummary`, `DataFact`) before passing them alongside retrieved literature chunks.
