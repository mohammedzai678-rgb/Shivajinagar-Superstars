"""Qdrant Vector Database wrapper supporting both embedded local storage and Qdrant Server."""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from ai.config import AISettings

NAMESPACE_HW2_CHUNKS = uuid.UUID("7b272a90-5440-4d3d-95c1-02b285c00201")
META_POINT_ID = str(uuid.uuid5(NAMESPACE_HW2_CHUNKS, "__collection_metadata__"))

_CLIENT_LOCK = threading.Lock()
_CLIENTS: dict[str, QdrantClient] = {}


def _get_shared_qdrant_client(qdrant_url: str, qdrant_path: str) -> QdrantClient:
    """Reuse a single QdrantClient per target so embedded local storage never hits file-lock conflicts."""
    key = f"url:{qdrant_url.strip()}" if qdrant_url.strip() else f"path:{Path(qdrant_path).resolve().as_posix()}"
    with _CLIENT_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            if qdrant_url.strip():
                client = QdrantClient(url=qdrant_url.strip(), timeout=15)
            else:
                target_dir = Path(qdrant_path)
                target_dir.mkdir(parents=True, exist_ok=True)
                client = QdrantClient(path=str(target_dir))
            _CLIENTS[key] = client
        return client


def close_all_qdrant_clients() -> None:
    with _CLIENT_LOCK:
        for c in _CLIENTS.values():
            try:
                c.close()
            except Exception:
                pass
        _CLIENTS.clear()


@dataclass
class RetrievedChunk:
    chunk_id: str
    score: float
    content: str
    source_id: str
    title: str
    authors: str
    year: int | None
    publisher: str
    doi: str
    url: str
    document_type: str
    topics: list[str]
    page: int | None
    source_filename: str
    verification_status: str
    approval_status: str
    via_curated_summary: bool


class QdrantVectorStore:
    def __init__(self, settings: AISettings) -> None:
        self.settings = settings
        self.collection = settings.QDRANT_COLLECTION
        self.client = _get_shared_qdrant_client(settings.QDRANT_URL, settings.QDRANT_PATH)
        self._op_lock = threading.Lock()

    def collection_exists(self) -> bool:
        try:
            cols = self.client.get_collections().collections
            return any(c.name == self.collection for c in cols)
        except Exception:
            return False

    def ensure_collection(self, dim: int, provider_id: str, rebuild: bool = False) -> None:
        with self._op_lock:
            exists = self.collection_exists()
            if exists and rebuild:
                self.client.delete_collection(self.collection)
                exists = False

            if not exists:
                self.client.create_collection(
                    collection_name=self.collection,
                    vectors_config=qmodels.VectorParams(size=dim, distance=qmodels.Distance.COSINE),
                )
                self._write_metadata_point(dim, provider_id)
                return

            # Validate embedding provider & dimension match existing collection
            info = self.client.get_collection(self.collection)
            vec_cfg = info.config.params.vectors
            existing_dim = getattr(vec_cfg, "size", dim)
            if existing_dim != dim:
                raise ValueError(
                    f"Vector dimension mismatch on collection '{self.collection}': "
                    f"collection has dim={existing_dim}, embedder {provider_id} has dim={dim}. "
                    f"Re-run scripts/ingest_research.py --rebuild."
                )
            existing_meta = self.get_collection_metadata()
            if existing_meta and existing_meta.get("provider_id") and existing_meta["provider_id"] != provider_id:
                raise ValueError(
                    f"Embedding provider mismatch on collection '{self.collection}': "
                    f"collection indexed with '{existing_meta['provider_id']}', active embedder is '{provider_id}'. "
                    f"Re-run scripts/ingest_research.py --rebuild."
                )

    def _write_metadata_point(self, dim: int, provider_id: str) -> None:
        zero_vec = [0.0] * dim
        zero_vec[0] = 1e-6
        self.client.upsert(
            collection_name=self.collection,
            points=[
                qmodels.PointStruct(
                    id=META_POINT_ID,
                    vector=zero_vec,
                    payload={"_is_meta": True, "provider_id": provider_id, "dim": dim},
                )
            ],
        )

    def get_collection_metadata(self) -> dict[str, Any] | None:
        if not self.collection_exists():
            return None
        try:
            pts = self.client.retrieve(collection_name=self.collection, ids=[META_POINT_ID], with_payload=True)
            if pts and pts[0].payload:
                return dict(pts[0].payload)
        except Exception:
            pass
        return None

    def count_chunks(self) -> int:
        if not self.collection_exists():
            return 0
        try:
            total = self.client.count(collection_name=self.collection, exact=True).count
            return max(0, int(total) - (1 if self.get_collection_metadata() else 0))
        except Exception:
            return 0

    def health(self) -> str:
        try:
            if not self.collection_exists():
                return "empty"
            return "ok" if self.count_chunks() > 0 else "empty"
        except Exception:
            return "unavailable"

    def upsert_chunks(self, chunks: Sequence[dict[str, Any]], vectors: Sequence[Sequence[float]]) -> int:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have identical length")
        if not chunks:
            return 0

        points: list[qmodels.PointStruct] = []
        for ch, vec in zip(chunks, vectors):
            point_uuid = str(uuid.uuid5(NAMESPACE_HW2_CHUNKS, str(ch["chunk_id"])))
            payload = dict(ch)
            payload["_is_meta"] = False
            points.append(qmodels.PointStruct(id=point_uuid, vector=list(vec), payload=payload))

        batch_size = 128
        with self._op_lock:
            for start in range(0, len(points), batch_size):
                self.client.upsert(collection_name=self.collection, points=points[start : start + batch_size])
        return len(points)

    def search(
        self,
        query_vector: Sequence[float],
        top_k: int = 5,
        min_score: float = 0.05,
        topic: str | None = None,
        document_type: str | None = None,
        only_approved_protocols: bool = False,
    ) -> list[RetrievedChunk]:
        if not self.collection_exists():
            return []

        must_conditions: list[Any] = [
            qmodels.FieldCondition(key="_is_meta", match=qmodels.MatchValue(value=False))
        ]
        if topic:
            must_conditions.append(
                qmodels.FieldCondition(key="topics", match=qmodels.MatchAny(any=[topic]))
            )
        if document_type:
            must_conditions.append(
                qmodels.FieldCondition(key="document_type", match=qmodels.MatchValue(value=document_type))
            )
        if only_approved_protocols:
            must_conditions.append(
                qmodels.FieldCondition(key="approval_status", match=qmodels.MatchValue(value="approved"))
            )

        q_filter = qmodels.Filter(must=must_conditions)

        # Support both qdrant-client >=1.10 query_points() and older search()
        if hasattr(self.client, "query_points"):
            res = self.client.query_points(
                collection_name=self.collection,
                query=list(query_vector),
                query_filter=q_filter,
                limit=top_k,
                with_payload=True,
            )
            hits = res.points
        else:
            hits = self.client.search(  # type: ignore[attr-defined]
                collection_name=self.collection,
                query_vector=list(query_vector),
                query_filter=q_filter,
                limit=top_k,
                with_payload=True,
            )

        out: list[RetrievedChunk] = []
        for h in hits:
            score = float(h.score or 0.0)
            if score < min_score:
                continue
            p = h.payload or {}
            out.append(
                RetrievedChunk(
                    chunk_id=str(p.get("chunk_id", "")),
                    score=score,
                    content=str(p.get("content", "")),
                    source_id=str(p.get("source_id", "")),
                    title=str(p.get("title", "Untitled Source")),
                    authors=str(p.get("authors", "")),
                    year=int(p["year"]) if p.get("year") is not None else None,
                    publisher=str(p.get("publisher", "")),
                    doi=str(p.get("doi", "")),
                    url=str(p.get("url", "")),
                    document_type=str(p.get("document_type", "document")),
                    topics=list(p.get("topics") or []),
                    page=int(p["page"]) if p.get("page") is not None else None,
                    source_filename=str(p.get("source_filename", "")),
                    verification_status=str(p.get("verification_status", "verified")),
                    approval_status=str(p.get("approval_status", "n/a")),
                    via_curated_summary=bool(p.get("via_curated_summary", False)),
                )
            )
        return out
