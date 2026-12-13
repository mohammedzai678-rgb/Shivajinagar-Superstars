"""Legally download open-access / public-domain documents listed in knowledge_base/research_sources.json.

Policy:
- Downloads ONLY entries that have a non-null ``download_url`` AND ``access`` in
  ``{"open_access", "public_domain"}``.
- Sets a transparent academic User-Agent and never attempts to bypass paywalls or anti-bot gates.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT_DIR = Path(__file__).resolve().parents[1]
PERMISSIVE_ACCESS = {"open_access", "public_domain"}


def fetch_open_documents(limit: int | None = None) -> dict[str, int]:
    sources_file = ROOT_DIR / "knowledge_base" / "research_sources.json"
    if not sources_file.is_file():
        raise FileNotFoundError(f"Missing {sources_file}")

    doc = json.loads(sources_file.read_text(encoding="utf-8"))
    out_dir = ROOT_DIR / "knowledge_base" / "documents" / "downloaded"
    out_dir.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    skipped = 0
    failed = 0

    headers = {"User-Agent": "HW2-Aerospace-Research-Prototype/1.0 (Open-Science Ingestion)"}
    with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as client:
        for entry in doc.get("sources", []):
            dl_url = entry.get("download_url")
            access = str(entry.get("access") or "").lower()
            if not dl_url or access not in PERMISSIVE_ACCESS:
                skipped += 1
                continue
            if limit is not None and downloaded >= limit:
                break

            target = out_dir / f"{entry['id']}.pdf"
            if target.is_file() and target.stat().st_size > 1024:
                skipped += 1
                continue

            try:
                resp = client.get(str(dl_url))
                ctype = resp.headers.get("content-type", "").lower()
                if resp.status_code == 200 and ("pdf" in ctype or resp.content[:4] == b"%PDF"):
                    target.write_bytes(resp.content)
                    downloaded += 1
                else:
                    failed += 1
            except Exception:
                failed += 1

    return {"downloaded": downloaded, "skipped": skipped, "failed": failed}


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch permissive open-access PDFs for HW-2 RAG.")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    res = fetch_open_documents(limit=args.limit)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
