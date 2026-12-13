"""RAG retrieval, context formatting, and strict verified citation mapping."""
from __future__ import annotations

import re
import logging
import math
import threading
from dataclasses import dataclass
from pathlib import Path

from ai.config import AISettings
from ai.embeddings.provider import STOPWORDS, TOKEN_RE, _stem_lite, get_embedder
from ai.interfaces import SourceRef
from ai.vector_db.qdrant_store import QdrantVectorStore, RetrievedChunk

logger = logging.getLogger("hw2.ai.retriever")
_INDEX_LOCK = threading.Lock()
_RERANK_VECTOR_WEIGHT = 0.58
_RERANK_LEXICAL_WEIGHT = 0.42

CITATION_TAG_RE = re.compile(r"\[(\d+)\]")


@dataclass
class RetrievalBundle:
    chunks: list[RetrievedChunk]
    sources: list[SourceRef]
    context_block: str


class RAGRetriever:
    def __init__(self, settings: AISettings) -> None:
        self.settings = settings
        self.embedder = get_embedder(settings)
        self.store = QdrantVectorStore(settings)
        self._index_checked = False

    def _ensure_knowledge_base(self) -> None:
        """Build the local index on first use so research retrieval works on a fresh install."""
        if self._index_checked:
            return
        with _INDEX_LOCK:
            if self.store.count_chunks() > 0:
                self._index_checked = True
                return
            repo_root = Path(__file__).resolve().parents[2]
            if not (repo_root / "knowledge_base").is_dir():
                logger.warning("Knowledge base folder is missing at %s", repo_root)
                return
            from ai.rag.ingestion import ingest_knowledge_base

            summary = ingest_knowledge_base(
                repo_root=repo_root,
                settings=self.settings,
                sync_sql_metadata=False,
            )
            logger.info(
                "Built local research index on demand: %s chunks",
                summary.get("total_collection_chunks", 0),
            )
            self._index_checked = summary.get("total_collection_chunks", 0) > 0

    @staticmethod
    def _terms(text: str) -> list[str]:
        normalized = text.casefold().replace("₂", "2").replace("₃", "3")
        return [
            _stem_lite(token)
            for token in TOKEN_RE.findall(normalized)
            if token not in STOPWORDS
        ]

    @classmethod
    def _hybrid_rerank(cls, query: str, hits: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Blend vector similarity with IDF-weighted query-term coverage."""
        if not hits:
            return []

        query_terms = list(dict.fromkeys(cls._terms(query)))
        if not query_terms:
            return sorted(hits, key=lambda hit: hit.score, reverse=True)

        document_terms = [
            set(cls._terms(" ".join((hit.title, " ".join(hit.topics), hit.content))))
            for hit in hits
        ]
        doc_count = len(document_terms)
        document_frequency = {
            term: sum(term in terms for terms in document_terms)
            for term in query_terms
        }
        term_weights = {
            term: math.log(1.0 + (doc_count - frequency + 0.5) / (frequency + 0.5))
            for term, frequency in document_frequency.items()
            if frequency > 0
        }
        total_weight = sum(term_weights.values()) or 1.0
        matched_query_terms = [term for term in query_terms if term in term_weights]
        query_bigrams = {
            (left, right)
            for left, right in zip(query_terms, query_terms[1:])
            if left in term_weights and right in term_weights
        }

        for hit, terms in zip(hits, document_terms):
            coverage = sum(term_weights[term] for term in matched_query_terms if term in terms) / total_weight
            if query_bigrams:
                content_terms = cls._terms(hit.content)
                present_bigrams = set(zip(content_terms, content_terms[1:]))
                bigram_coverage = len(query_bigrams & present_bigrams) / len(query_bigrams)
                lexical_score = 0.8 * coverage + 0.2 * bigram_coverage
            else:
                lexical_score = coverage
            vector_score = max(0.0, min(1.0, float(hit.score or 0.0)))
            hit.score = round(
                _RERANK_VECTOR_WEIGHT * vector_score + _RERANK_LEXICAL_WEIGHT * lexical_score,
                4,
            )

        return sorted(hits, key=lambda hit: hit.score, reverse=True)

    def retrieve(
        self,
        query: str,
        top_k: int | None = None,
        topic: str | None = None,
        document_type: str | None = None,
        only_approved_protocols: bool = False,
    ) -> RetrievalBundle:
        k = top_k or self.settings.RAG_TOP_K
        self._ensure_knowledge_base()
        q_vec = self.embedder.embed_query(query)
        raw_hits = self.store.search(
            query_vector=q_vec,
            top_k=min(max(k * 6, 24), 80),
            min_score=-1.0,
            topic=topic,
            document_type=document_type,
            only_approved_protocols=only_approved_protocols,
        )
        ranked_hits = self._hybrid_rerank(query, raw_hits)

        # RAG_MIN_SCORE applies to the blended relevance score after reranking.
        selected: list[RetrievedChunk] = []
        seen_ids: set[str] = set()
        for hit in ranked_hits:
            if hit.score < self.settings.RAG_MIN_SCORE:
                continue
            if hit.chunk_id in seen_ids:
                continue
            seen_ids.add(hit.chunk_id)
            selected.append(hit)
            if len(selected) >= k:
                break

        # Assign 1-based citation numbers grouped by unique (source_id, page)
        sources: list[SourceRef] = []
        source_num_by_key: dict[tuple[str, int | None], int] = {}
        context_parts: list[str] = []

        for ch in selected:
            key = (ch.source_id, ch.page)
            if key not in source_num_by_key:
                n = len(sources) + 1
                source_num_by_key[key] = n
                ver_status = (
                    f"{ch.verification_status} (via curated summary)"
                    if ch.via_curated_summary and "curated" not in ch.verification_status
                    else ch.verification_status
                )
                sources.append(
                    SourceRef(
                        n=n,
                        title=ch.title,
                        authors=ch.authors,
                        year=ch.year,
                        doi=ch.doi,
                        url=ch.url,
                        page=ch.page,
                        verification_status=ver_status,
                        chunk_id=ch.chunk_id,
                        relevance_score=ch.score,
                    )
                )
            cite_n = source_num_by_key[key]
            # Keep metadata in the separate SourceRef list; repeating titles and
            # author names consumes prompt tokens and encourages bibliography
            # text in the answer instead of a concise cited conclusion.
            context_parts.append(f"[{cite_n}]\n{ch.content}")

        return RetrievalBundle(
            chunks=selected,
            sources=sources,
            context_block="\n\n".join(context_parts),
        )


def sanitize_citations(text: str, sources: list[SourceRef]) -> tuple[str, list[SourceRef]]:
    """Strip any out-of-range ``[n]`` citation markers so hallucinated citations never appear."""
    valid_map = {s.n: s for s in sources}
    used_nums: list[int] = []

    def _replace(match: re.Match[str]) -> str:
        n = int(match.group(1))
        if n in valid_map:
            if n not in used_nums:
                used_nums.append(n)
            return f"[{n}]"
        return ""

    cleaned = CITATION_TAG_RE.sub(_replace, text)
    cleaned = re.sub(r"  +", " ", cleaned).strip()
    if used_nums:
        return cleaned, [valid_map[n] for n in used_nums]
    return cleaned, sources
