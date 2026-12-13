"""Document extraction, text cleaning, YAML front-matter parsing, and page-preserving chunking."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ExtractedPage:
    page: int | None
    text: str


@dataclass
class ChunkRecord:
    chunk_id: str
    source_id: str
    chunk_index: int
    content: str
    title: str
    authors: str
    year: int | None
    publisher: str
    doi: str
    url: str
    document_type: str
    topics: list[str] = field(default_factory=list)
    page: int | None = None
    section: str = ""
    source_filename: str = ""
    verification_status: str = "verified"
    approval_status: str = "n/a"
    via_curated_summary: bool = False

    def to_payload(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "source_id": self.source_id,
            "chunk_index": self.chunk_index,
            "content": self.content,
            "title": self.title,
            "authors": self.authors,
            "year": self.year,
            "publisher": self.publisher,
            "doi": self.doi,
            "url": self.url,
            "document_type": self.document_type,
            "topics": self.topics,
            "page": self.page,
            "section": self.section,
            "source_filename": self.source_filename,
            "verification_status": self.verification_status,
            "approval_status": self.approval_status,
            "via_curated_summary": self.via_curated_summary,
        }


def clean_extracted_text(raw: str) -> str:
    """De-hyphenate PDF line wraps, normalize newlines, and strip redundant whitespace."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    # Rejoin words hyphenated across PDF line breaks (e.g. "cardio-\nvascular")
    text = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_yaml_front_matter(md_text: str) -> tuple[dict[str, Any], str]:
    """Parse lightweight YAML front matter (``--- ... ---``) without external PyYAML dependency."""
    normalized = md_text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized

    end_idx = normalized.find("\n---\n", 4)
    if end_idx == -1:
        return {}, normalized

    header_block = normalized[4:end_idx]
    body = normalized[end_idx + 5 :].strip()
    meta: dict[str, Any] = {}
    current_list_key: str | None = None

    for line in header_block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key:
            item_val = stripped[2:].strip().strip('"').strip("'")
            meta.setdefault(current_list_key, []).append(item_val)
            continue

        current_list_key = None
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        k = key.strip()
        val = raw_val.strip()
        if not val:
            meta[k] = []
            current_list_key = k
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            if not inner:
                meta[k] = []
            else:
                meta[k] = [p.strip().strip('"').strip("'") for p in inner.split(",") if p.strip()]
        else:
            unquoted = val.strip('"').strip("'")
            if unquoted.isdigit():
                meta[k] = int(unquoted)
            elif unquoted.lower() in ("true", "false"):
                meta[k] = unquoted.lower() == "true"
            elif unquoted.lower() in ("null", "none"):
                meta[k] = None
            else:
                meta[k] = unquoted

    return meta, body


def extract_pdf_pages(pdf_path: Path) -> list[ExtractedPage]:
    """Extract 1-indexed pages from a PDF using pypdfium2 or PyPDF2."""
    pages: list[ExtractedPage] = []
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(str(pdf_path))
        for i in range(len(doc)):
            page_obj = doc[i]
            textpage = page_obj.get_textpage()
            txt = clean_extracted_text(textpage.get_text_range())
            if txt:
                pages.append(ExtractedPage(page=i + 1, text=txt))
        return pages
    except Exception:
        pass

    from PyPDF2 import PdfReader

    reader = PdfReader(str(pdf_path))
    for idx, pg in enumerate(reader.pages):
        txt = clean_extracted_text(pg.extract_text() or "")
        if txt:
            pages.append(ExtractedPage(page=idx + 1, text=txt))
    return pages


def _split_long_block(text: str, max_chars: int, overlap: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    start = 0
    step = max(100, max_chars - overlap)
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            # Prefer breaking on sentence or whitespace boundary
            boundary = max(text.rfind(". ", start, end), text.rfind("\n", start, end), text.rfind(" ", start, end))
            if boundary > start + (max_chars // 2):
                end = boundary + 1
        seg = text[start:end].strip()
        if seg:
            pieces.append(seg)
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return pieces


def chunk_pages(
    source_id: str,
    pages: list[ExtractedPage],
    meta: dict[str, Any],
    max_chars: int = 800,
    overlap: int = 120,
) -> list[ChunkRecord]:
    """Heading- and paragraph-aware chunker preserving 1-based page numbers."""
    chunks: list[ChunkRecord] = []
    chunk_idx = 0

    authors_val = meta.get("authors", "")
    if isinstance(authors_val, list):
        authors_str = ", ".join(str(a) for a in authors_val)
    else:
        authors_str = str(authors_val or "")

    topics_val = meta.get("topics") or []
    if isinstance(topics_val, str):
        topics_list = [topics_val]
    else:
        topics_list = [str(t) for t in topics_val]

    year_raw = meta.get("year")
    year_val = int(year_raw) if isinstance(year_raw, int) or (isinstance(year_raw, str) and year_raw.isdigit()) else None

    for pg in pages:
        cleaned = clean_extracted_text(pg.text)
        if not cleaned:
            continue
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
        current_section = ""
        buf = ""

        def _flush(buffer_text: str, sec: str) -> None:
            nonlocal chunk_idx
            for sub in _split_long_block(buffer_text, max_chars=max_chars, overlap=overlap):
                cid = f"{source_id}::c{chunk_idx:04d}"
                chunks.append(
                    ChunkRecord(
                        chunk_id=cid,
                        source_id=source_id,
                        chunk_index=chunk_idx,
                        content=sub,
                        title=str(meta.get("title") or source_id),
                        authors=authors_str,
                        year=year_val,
                        publisher=str(meta.get("publisher") or ""),
                        doi=str(meta.get("doi") or ""),
                        url=str(meta.get("url") or ""),
                        document_type=str(meta.get("document_type") or "document"),
                        topics=topics_list,
                        page=pg.page,
                        section=sec,
                        source_filename=str(meta.get("source_filename") or ""),
                        verification_status=str(meta.get("verification_status") or "verified"),
                        approval_status=str(meta.get("approval_status") or "n/a"),
                        via_curated_summary=bool(meta.get("via_curated_summary", False)),
                    )
                )
                chunk_idx += 1

        for para in paragraphs:
            if para.startswith("#"):
                current_section = para.lstrip("#").strip()[:180]
            candidate = f"{buf}\n\n{para}".strip() if buf else para
            if len(candidate) <= max_chars:
                buf = candidate
            else:
                if buf:
                    _flush(buf, current_section)
                    tail = buf[-overlap:] if overlap > 0 and len(buf) > overlap else ""
                    buf = f"{tail}\n\n{para}".strip() if tail else para
                else:
                    _flush(para, current_section)
                    buf = ""

        if buf:
            _flush(buf, current_section)

    return chunks
