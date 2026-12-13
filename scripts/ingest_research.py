"""Ingest verified aerospace biomedical research, operational protocols, and technical docs into Qdrant.

Usage:
    python scripts/ingest_research.py --rebuild --stats
    python scripts/ingest_research.py --only-notes --stats
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ai.config import AISettings
from ai.rag.ingestion import ingest_knowledge_base
from ai.rag.retriever import RAGRetriever


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest HW-2 research corpus and docs into Qdrant.")
    parser.add_argument("--rebuild", action="store_true", help="Drop and recreate the Qdrant collection cleanly")
    parser.add_argument("--only-notes", action="store_true", help="Ingest only curated research notes and protocols")
    parser.add_argument("--no-docs", action="store_true", help="Exclude docs/**/*.md technical documentation")
    parser.add_argument("--stats", action="store_true", help="Print detailed ingestion statistics and sample query")
    args = parser.parse_args()

    settings = AISettings()
    summary = ingest_knowledge_base(
        repo_root=ROOT_DIR,
        settings=settings,
        rebuild=args.rebuild,
        only_notes=args.only_notes,
        include_docs=not args.no_docs,
        sync_sql_metadata=True,
    )
    print(json.dumps(summary, indent=2))

    if args.stats and summary["total_collection_chunks"] > 0:
        retriever = RAGRetriever(settings)
        sample_q = "What are the documented effects of prolonged microgravity on cardiovascular health?"
        bundle = retriever.retrieve(sample_q, top_k=3)
        print("\nSample Retrieval Verification:")
        print(f"  Query: {sample_q}")
        for src in bundle.sources:
            print(f"  [{src.n}] {src.title} ({src.year}) — {src.authors} [{src.verification_status}]")


if __name__ == "__main__":
    main()
