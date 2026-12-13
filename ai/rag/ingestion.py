"""End-to-end RAG knowledge base ingestion pipeline for HW-2."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ai.config import AISettings
from ai.embeddings.provider import get_embedder
from ai.rag.chunker import ChunkRecord, ExtractedPage, chunk_pages, extract_pdf_pages, parse_yaml_front_matter
from ai.vector_db.qdrant_store import QdrantVectorStore

logger = logging.getLogger("hw2.ai.ingest")


def _extract_markdown_title(body: str, fallback: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
    return fallback


def collect_corpus_chunks(
    repo_root: Path,
    only_notes: bool = False,
    include_docs: bool = True,
) -> tuple[list[dict[str, Any]], list[ChunkRecord]]:
    """Discover and chunk curated research notes, downloaded open PDFs, protocols, and docs."""
    kb_dir = repo_root / "knowledge_base"
    sources_json_path = kb_dir / "research_sources.json"
    source_meta_by_id: dict[str, dict[str, Any]] = {}

    if sources_json_path.is_file():
        data = json.loads(sources_json_path.read_text(encoding="utf-8"))
        for entry in data.get("sources", []):
            sid = str(entry["id"])
            source_meta_by_id[sid] = dict(entry)

    documents_summary: list[dict[str, Any]] = []
    all_chunks: list[ChunkRecord] = []

    # 1. Curated research summary notes (knowledge_base/documents/notes/*.md)
    notes_dir = kb_dir / "documents" / "notes"
    if notes_dir.is_dir():
        for md_file in sorted(notes_dir.glob("*.md")):
            raw = md_file.read_text(encoding="utf-8")
            fm, body = parse_yaml_front_matter(raw)
            sid = str(fm.get("source_id") or md_file.stem)
            json_entry = source_meta_by_id.get(sid, {})
            merged_meta = {
                "title": fm.get("title") or json_entry.get("title") or _extract_markdown_title(body, sid),
                "authors": fm.get("authors") or json_entry.get("authors") or [],
                "year": fm.get("year") or json_entry.get("year"),
                "publisher": fm.get("publisher") or json_entry.get("publisher") or "",
                "doi": fm.get("doi") or json_entry.get("doi") or "",
                "url": fm.get("url") or json_entry.get("url") or "",
                "document_type": fm.get("document_type") or json_entry.get("document_type") or "curated_summary",
                "topics": fm.get("topics") or json_entry.get("topics") or [],
                "supports_features": json_entry.get("supports_features") or [],
                "license": json_entry.get("license") or "",
                "source_filename": md_file.relative_to(repo_root).as_posix(),
                "verification_status": fm.get("verification_status") or json_entry.get("verification_status") or "verified",
                "approval_status": "n/a",
                "via_curated_summary": True,
            }
            doc_chunks = chunk_pages(sid, [ExtractedPage(page=1, text=body)], merged_meta)
            if doc_chunks:
                all_chunks.extend(doc_chunks)
                documents_summary.append({"source_id": sid, **merged_meta, "chunks": len(doc_chunks)})

    # 2. Downloaded open-access / public-domain PDFs (knowledge_base/documents/downloaded/*.pdf)
    dl_dir = kb_dir / "documents" / "downloaded"
    if not only_notes and dl_dir.is_dir():
        for pdf_file in sorted(dl_dir.glob("*.pdf")):
            sid_base = pdf_file.stem
            json_entry = source_meta_by_id.get(sid_base, {})
            pdf_sid = f"{sid_base}_pdf"
            merged_meta = {
                "title": json_entry.get("title") or pdf_file.stem,
                "authors": json_entry.get("authors") or [],
                "year": json_entry.get("year"),
                "publisher": json_entry.get("publisher") or "",
                "doi": json_entry.get("doi") or "",
                "url": json_entry.get("url") or json_entry.get("download_url") or "",
                "document_type": json_entry.get("document_type") or "pdf",
                "topics": json_entry.get("topics") or [],
                "supports_features": json_entry.get("supports_features") or [],
                "license": json_entry.get("license") or "",
                "source_filename": pdf_file.relative_to(repo_root).as_posix(),
                "verification_status": json_entry.get("verification_status") or "verified",
                "approval_status": "n/a",
                "via_curated_summary": False,
            }
            pages = extract_pdf_pages(pdf_file)
            doc_chunks = chunk_pages(pdf_sid, pages, merged_meta)
            if doc_chunks:
                all_chunks.extend(doc_chunks)
                documents_summary.append({"source_id": pdf_sid, **merged_meta, "chunks": len(doc_chunks)})

    # 3. Emergency & operational protocols (knowledge_base/protocols/*.md)
    prot_dir = kb_dir / "protocols"
    if prot_dir.is_dir():
        for p_file in sorted(prot_dir.glob("*.md")):
            raw = p_file.read_text(encoding="utf-8")
            fm, body = parse_yaml_front_matter(raw)
            sid = str(fm.get("protocol_id") or fm.get("source_id") or f"protocol_{p_file.stem}")
            approval = str(fm.get("approval_status") or "draft_requires_medical_officer_approval")
            merged_meta = {
                "title": fm.get("title") or _extract_markdown_title(body, p_file.stem),
                "authors": fm.get("authors") or ["HW-2 Engineering & Flight Operations"],
                "year": fm.get("year") or 2026,
                "publisher": fm.get("publisher") or "HW-2 Operational Protocol Library",
                "doi": "",
                "url": "",
                "document_type": "protocol",
                "topics": fm.get("topics") or ["space_medicine_emergency"],
                "supports_features": ["sos_system", "assistant_rag"],
                "license": "internal",
                "source_filename": p_file.relative_to(repo_root).as_posix(),
                "verification_status": "verified",
                "approval_status": approval,
                "via_curated_summary": False,
            }
            doc_chunks = chunk_pages(sid, [ExtractedPage(page=1, text=body)], merged_meta)
            if doc_chunks:
                all_chunks.extend(doc_chunks)
                documents_summary.append({"source_id": sid, **merged_meta, "chunks": len(doc_chunks)})

    # 4. Technical system documentation (docs/**/*.md)
    docs_dir = repo_root / "docs"
    if not only_notes and include_docs and docs_dir.is_dir():
        for d_file in sorted(docs_dir.rglob("*.md")):
            raw = d_file.read_text(encoding="utf-8")
            fm, body = parse_yaml_front_matter(raw)
            rel_posix = d_file.relative_to(repo_root).as_posix()
            slug = rel_posix.replace("/", "_").replace(".md", "").lower()
            sid = f"doc_{slug}"
            subcat = d_file.parent.name
            topics = ["project_documentation"]
            if subcat == "research":
                topics.append("long_duration_spaceflight")
            elif subcat == "biomedical":
                topics.append("sensor_reliability_signal_processing")
            merged_meta = {
                "title": fm.get("title") or _extract_markdown_title(body, d_file.stem),
                "authors": ["HW-2 Multidisciplinary Engineering Team"],
                "year": 2026,
                "publisher": "HW-2 Technical Documentation",
                "doi": "",
                "url": rel_posix,
                "document_type": "technical_documentation",
                "topics": topics,
                "supports_features": ["assistant_rag"],
                "license": "project",
                "source_filename": rel_posix,
                "verification_status": "verified",
                "approval_status": "n/a",
                "via_curated_summary": False,
            }
            doc_chunks = chunk_pages(sid, [ExtractedPage(page=1, text=body)], merged_meta)
            if doc_chunks:
                all_chunks.extend(doc_chunks)
                documents_summary.append({"source_id": sid, **merged_meta, "chunks": len(doc_chunks)})

    return documents_summary, all_chunks


def ingest_knowledge_base(
    repo_root: Path,
    settings: AISettings | None = None,
    rebuild: bool = False,
    only_notes: bool = False,
    include_docs: bool = True,
    sync_sql_metadata: bool = True,
) -> dict[str, Any]:
    """Ingest knowledge base into Qdrant, write processed JSONL manifest, and mirror metadata to SQL."""
    cfg = settings or AISettings()
    embedder = get_embedder(cfg)
    store = QdrantVectorStore(cfg)

    store.ensure_collection(dim=embedder.dimension, provider_id=embedder.provider_id, rebuild=rebuild)
    docs_summary, chunks = collect_corpus_chunks(
        repo_root=repo_root, only_notes=only_notes, include_docs=include_docs
    )

    payloads = [c.to_payload() for c in chunks]
    vectors = embedder.embed_texts([c.content for c in chunks]) if chunks else []
    upserted = store.upsert_chunks(payloads, vectors)

    # Write processed chunk manifest to knowledge_base/processed/chunks_manifest.jsonl
    processed_dir = repo_root / "knowledge_base" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = processed_dir / "chunks_manifest.jsonl"
    with manifest_path.open("w", encoding="utf-8") as fh:
        for p in payloads:
            fh.write(json.dumps(p, ensure_ascii=False) + "\n")

    # Best-effort mirror to relational tables (research_documents & knowledge_chunks)
    sql_mirrored = False
    if sync_sql_metadata and docs_summary:
        try:
            from backend.app.database.session import get_session_factory, init_db
            from backend.app.models.entities import KnowledgeChunk, ResearchDocument, utcnow

            init_db()
            sf = get_session_factory()
            db = sf()
            try:
                now = utcnow()
                for d in docs_summary:
                    authors_raw = d.get("authors") or []
                    authors_list = authors_raw if isinstance(authors_raw, list) else [str(authors_raw)]
                    doc_row = db.get(ResearchDocument, d["source_id"])
                    if doc_row is None:
                        doc_row = ResearchDocument(
                            source_id=d["source_id"],
                            title=str(d["title"]),
                            authors_json=[str(a) for a in authors_list],
                            year=d.get("year"),
                            publisher=str(d.get("publisher") or ""),
                            doi=str(d.get("doi") or ""),
                            url=str(d.get("url") or ""),
                            document_type=str(d["document_type"]),
                            topics_json=list(d.get("topics") or []),
                            supports_features_json=list(d.get("supports_features") or []),
                            verification_status=str(d.get("verification_status") or "verified"),
                            license=str(d.get("license") or ""),
                            ingested_at=now,
                        )
                        db.add(doc_row)
                    else:
                        doc_row.title = str(d["title"])
                        doc_row.ingested_at = now
                db.flush()

                for c in chunks:
                    kc = db.get(KnowledgeChunk, c.chunk_id)
                    tok_est = max(1, len(c.content) // 4)
                    if kc is None:
                        db.add(
                            KnowledgeChunk(
                                chunk_id=c.chunk_id,
                                source_id=c.source_id,
                                chunk_index=c.chunk_index,
                                page=c.page,
                                section=c.section,
                                content=c.content,
                                token_estimate=tok_est,
                                created_at=now,
                            )
                        )
                    else:
                        kc.content = c.content
                        kc.token_estimate = tok_est
                db.commit()
                sql_mirrored = True
            finally:
                db.close()
        except Exception as exc:
            logger.debug("SQL metadata mirror skipped: %s", exc)

    by_type: dict[str, int] = {}
    for d in docs_summary:
        dt = str(d["document_type"])
        by_type[dt] = by_type.get(dt, 0) + int(d["chunks"])

    return {
        "embedding_provider": embedder.provider_id,
        "dimension": embedder.dimension,
        "collection": cfg.QDRANT_COLLECTION,
        "documents_ingested": len(docs_summary),
        "chunks_upserted": upserted,
        "total_collection_chunks": store.count_chunks(),
        "chunks_by_type": by_type,
        "manifest_path": str(manifest_path),
        "sql_mirrored": sql_mirrored,
    }
