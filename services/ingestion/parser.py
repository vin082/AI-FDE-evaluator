"""Resume document parser supporting PDF, DOCX, and plain text/Markdown."""

from __future__ import annotations

import io
from pathlib import Path


def extract_resume_text(raw_bytes: bytes, filename: str) -> str:
    """Extract clean plain text from an uploaded resume file."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(p.strip() for p in pages if p.strip())

    if ext == ".docx":
        from docx import Document

        doc = Document(io.BytesIO(raw_bytes))
        paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        return "\n".join(paras)

    return raw_bytes.decode("utf-8", errors="replace").strip()
