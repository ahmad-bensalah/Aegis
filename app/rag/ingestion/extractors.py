"""Text extraction for PDF, DOCX, TXT and Markdown.

PDF text is extracted page by page with pypdf so every chunk keeps its page number.
Scanned PDFs (images only) produce no text; ingestion then fails with a clear message
instead of indexing an empty document. OCR is out of scope (see README limitations).
"""

from __future__ import annotations

import io
import re

from pydantic import BaseModel, Field

from app.core.exceptions import ValidationFailed

MAX_PDF_PAGES = 2000


class PageText(BaseModel):
    page_number: int | None = None
    text: str


class ExtractedDocument(BaseModel):
    pages: list[PageText] = Field(default_factory=list)
    title: str | None = None
    page_count: int | None = None

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)


_WS = re.compile(r"[ \t\r\f\v]+")
_MANY_NEWLINES = re.compile(r"\n{3,}")


def _tidy(text: str) -> str:
    text = text.replace("\t", " ")
    text = _WS.sub(" ", text)
    return _MANY_NEWLINES.sub("\n\n", text).strip()


def extract_pdf(data: bytes) -> ExtractedDocument:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
    except PdfReadError as exc:
        raise ValidationFailed("Could not read the PDF file") from exc
    if reader.is_encrypted:
        raise ValidationFailed("Encrypted PDFs are not supported")
    if len(reader.pages) > MAX_PDF_PAGES:
        raise ValidationFailed(f"PDF has more than {MAX_PDF_PAGES} pages")
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = _tidy(page.extract_text() or "")
        if text:
            pages.append(PageText(page_number=index, text=text))
    title = None
    if reader.metadata is not None and reader.metadata.title:
        title = str(reader.metadata.title)[:255]
    return ExtractedDocument(pages=pages, title=title, page_count=len(reader.pages))


def extract_docx(data: bytes) -> ExtractedDocument:
    import docx

    document = docx.Document(io.BytesIO(data))
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    title = document.core_properties.title or None
    return ExtractedDocument(pages=[PageText(text=_tidy("\n".join(parts)))], title=title)


def extract_text(data: bytes, *, markdown: bool) -> ExtractedDocument:
    text = data.decode("utf-8-sig")
    title = None
    if markdown:
        for line in text.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()[:255]
                break
    return ExtractedDocument(pages=[PageText(text=_tidy(text))], title=title)


def extract(ext: str, data: bytes) -> ExtractedDocument:
    if ext == ".pdf":
        doc = extract_pdf(data)
    elif ext == ".docx":
        doc = extract_docx(data)
    else:
        doc = extract_text(data, markdown=ext == ".md")
    if not doc.full_text.strip():
        raise ValidationFailed("No extractable text found (scanned or empty document?)")
    return doc
