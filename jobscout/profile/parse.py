"""Resume file (PDF, DOCX, TXT, MD) -> plain text."""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path

SUPPORTED = (".pdf", ".docx", ".txt", ".md")
_SPACES = re.compile(r"[ \t ]+")
_BLANKS = re.compile(r"\n{3,}")


class ResumeError(ValueError):
    """The file can't be read as a resume."""


def resume_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resume_text(data: bytes, filename: str) -> str:
    """Text of a resume file's bytes; the extension decides the format."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        text = _pdf_text(data)
    elif suffix == ".docx":
        text = _docx_text(data)
    elif suffix in (".txt", ".md"):
        text = data.decode("utf-8", errors="replace")
    else:
        raise ResumeError(f"unsupported resume format {suffix or filename!r}; use one of {', '.join(SUPPORTED)}")
    text = _tidy(text)
    if len(text) < 40:
        raise ResumeError(
            "found almost no text in the resume - if it's a scanned PDF, export it with selectable text, or use DOCX"
        )
    return text


def read_resume(path: str | Path) -> tuple[str, str]:
    """``(text, sha256)`` of the resume at ``path``."""
    data = Path(path).read_bytes()
    return resume_text(data, str(path)), resume_hash(data)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except (PdfReadError, ValueError, KeyError) as exc:
        raise ResumeError(f"couldn't read the PDF: {exc}") from exc


def _docx_text(data: bytes) -> str:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - python-docx raises assorted errors for bad files
        raise ResumeError(f"couldn't read the DOCX: {exc}") from exc
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells if cell.text.strip()))
    return "\n".join(parts)


def _tidy(text: str) -> str:
    lines = (_SPACES.sub(" ", line).strip() for line in text.replace("\r", "\n").splitlines())
    return _BLANKS.sub("\n\n", "\n".join(lines)).strip()
