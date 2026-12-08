"""Resume document parser supporting PDF, DOCX (paragraphs + tables), and plain text/Markdown."""

from __future__ import annotations

import io
from pathlib import Path


def extract_resume_text(raw_bytes: bytes, filename: str) -> str:
    """Extract clean plain text from an uploaded resume file."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [page.extract_text() or "" for page in reader.pages]
        except Exception as exc:
            raise ValueError(f"Unable to parse PDF resume: {exc}") from exc
        return "\n".join(p.strip() for p in pages if p.strip())

    if ext == ".docx":
        from docx import Document

        try:
            doc = Document(io.BytesIO(raw_bytes))
            chunks = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    row_cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if row_cells:
                        chunks.append(" | ".join(row_cells))
        except Exception as exc:
            raise ValueError(f"Unable to parse DOCX resume: {exc}") from exc
        return "\n".join(chunks)

    return raw_bytes.decode("utf-8", errors="replace").strip()
