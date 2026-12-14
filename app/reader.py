"""Read text out of a resume file, one page at a time so memory stays small."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

_PDFIUM_LOCK = threading.Lock()   # pdfium crashes Python if two threads use it at once
MAX_CHARS = 40_000          # a resume longer than this is cut; flagged
SCANNED_CHARS_PER_PAGE = 80  # fewer characters than this on average: probably a scan


@dataclass
class ReadResult:
    text: str
    pages: int = 0
    scanned: bool = False
    truncated: bool = False
    error: str | None = None


def _read_pdf(path: Path) -> ReadResult:
    """Fast reader first (pdfium, about 20x faster); the slower pdfplumber is the fallback."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return _read_pdf_plumber(path)
    try:
        with _PDFIUM_LOCK:
            return _pdfium_pages(pdfium, path)
    except Exception:
        return _read_pdf_plumber(path)            # unusual file: let the slower reader try before giving up


def _pdfium_pages(pdfium, path: Path) -> ReadResult:
    parts: list[str] = []
    total = pages = 0
    doc = pdfium.PdfDocument(str(path))
    try:
        for i in range(len(doc)):
            pages += 1
            page = doc[i]
            tp = page.get_textpage()
            t = tp.get_text_range() or ""
            tp.close()
            page.close()
            parts.append(t.replace("\r\n", "\n"))
            total += len(t)
            if total > MAX_CHARS:
                break
    finally:
        doc.close()
    text = "\n".join(parts)
    scanned = pages > 0 and total / pages < SCANNED_CHARS_PER_PAGE
    return ReadResult(text=text[:MAX_CHARS], pages=pages, scanned=scanned, truncated=len(text) > MAX_CHARS)


def _read_pdf_plumber(path: Path) -> ReadResult:
    import pdfplumber

    parts: list[str] = []
    total = 0
    pages = 0
    try:
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                pages += 1
                t = page.extract_text() or ""
                parts.append(t)
                total += len(t)
                page.flush_cache()
                if total > MAX_CHARS:
                    break
    except Exception as exc:  # corrupt or encrypted file
        return ReadResult(text="", error=f"Could not open PDF ({type(exc).__name__})")
    text = "\n".join(parts)
    scanned = pages > 0 and total / pages < SCANNED_CHARS_PER_PAGE
    return ReadResult(text=text[:MAX_CHARS], pages=pages, scanned=scanned, truncated=len(text) > MAX_CHARS)


def _read_docx(path: Path) -> ReadResult:
    import docx

    try:
        d = docx.Document(str(path))
    except Exception as exc:
        return ReadResult(text="", error=f"Could not open Word file ({type(exc).__name__})")
    lines = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            lines.append(" | ".join(c.text.strip() for c in row.cells))
    text = "\n".join(lines)
    return ReadResult(text=text[:MAX_CHARS], pages=1, truncated=len(text) > MAX_CHARS)


def _read_txt(path: Path) -> ReadResult:
    text = path.read_text(encoding="utf-8", errors="replace")
    return ReadResult(text=text[:MAX_CHARS], pages=1, truncated=len(text) > MAX_CHARS)


def read_resume(path: Path) -> ReadResult:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _read_pdf(path)
    if ext == ".docx":
        return _read_docx(path)
    if ext == ".txt":
        return _read_txt(path)
    return ReadResult(text="", error=f"Unsupported file type {ext}")
