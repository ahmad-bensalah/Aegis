"""Upload checks: extension, size, and file signature.

The extension alone is not trusted. A ``.pdf`` must start with ``%PDF-``, a ``.docx`` must be
a ZIP with ``word/document.xml`` and a sane uncompressed size (zip-bomb guard), and text
files must be valid UTF-8 without NUL bytes.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import PurePath

from app.core.exceptions import PayloadTooLarge, UnsupportedMediaType, ValidationFailed

CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

MAX_DOCX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_DOCX_RATIO = 100  # uncompressed / compressed


def detect_extension(filename: str, allowed: list[str]) -> str:
    ext = PurePath(filename).suffix.lower()
    if ext not in allowed or ext not in CONTENT_TYPES:
        raise UnsupportedMediaType(
            f"File type '{ext or 'none'}' is not allowed. Allowed: {', '.join(allowed)}"
        )
    return ext


def validate_upload(filename: str, data: bytes, *, allowed: list[str], max_bytes: int) -> tuple[str, str]:
    """Return (extension, content_type) or raise."""
    if not data:
        raise ValidationFailed("The file is empty")
    if len(data) > max_bytes:
        raise PayloadTooLarge(f"File is larger than {max_bytes // (1024 * 1024)} MB")
    ext = detect_extension(filename, allowed)

    if ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise UnsupportedMediaType("File does not look like a PDF")
    elif ext == ".docx":
        _check_docx(data)
    else:
        if b"\x00" in data:
            raise UnsupportedMediaType("Text file contains binary data")
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UnsupportedMediaType("Text files must be UTF-8") from exc
    return ext, CONTENT_TYPES[ext]


def _check_docx(data: bytes) -> None:
    if not data.startswith(b"PK\x03\x04"):
        raise UnsupportedMediaType("File does not look like a DOCX document")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                raise UnsupportedMediaType("ZIP archive is not a Word document")
            total = sum(i.file_size for i in zf.infolist())
            compressed = sum(i.compress_size for i in zf.infolist()) or 1
            if total > MAX_DOCX_UNCOMPRESSED or total / compressed > MAX_DOCX_RATIO:
                raise UnsupportedMediaType("DOCX expands to an unsafe size")
    except zipfile.BadZipFile as exc:
        raise UnsupportedMediaType("Corrupt DOCX file") from exc
