from __future__ import annotations

import io
import zipfile

import pytest

from app.core.container import Container
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    PayloadTooLarge,
    UnsupportedMediaType,
    ValidationFailed,
)
from app.rag.chunking.chunker import chunk_document, chunk_words
from app.rag.ingestion.extractors import ExtractedDocument, PageText, extract
from app.rag.ingestion.validators import validate_upload
from app.security.principal import Principal
from tests.helpers import POISONED_DOC, SECURITY_DOC, build_docx, build_pdf

ALLOWED = [".pdf", ".txt", ".md", ".docx"]


def test_chunk_words_overlap_and_coverage() -> None:
    text = " ".join(f"w{i}" for i in range(25))
    chunks = chunk_words(text, chunk_size=10, overlap=3)
    assert chunks[0].split()[:2] == ["w0", "w1"]
    assert chunks[1].split()[0] == "w7"  # step = 10 - 3
    assert chunks[-1].split()[-1] == "w24"


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (5, 5), (5, -1)])
def test_chunk_words_rejects_bad_settings(size: int, overlap: int) -> None:
    with pytest.raises(ValueError, match=r"chunk_size|overlap"):
        chunk_words("a b c", size, overlap)


def test_chunk_document_keeps_page_numbers_and_stable_ids() -> None:
    doc = ExtractedDocument(
        pages=[PageText(page_number=1, text="alpha " * 30), PageText(page_number=2, text="beta " * 5)]
    )
    chunks = chunk_document("d" * 32, doc, chunk_size=20, overlap=5)
    assert [c.page_number for c in chunks] == [1, 1, 2]
    assert chunks[0].chunk_id == "d" * 32 + ":0000"
    assert [c.chunk_index for c in chunks] == [0, 1, 2]


def test_validate_upload_checks_signature_not_extension() -> None:
    with pytest.raises(UnsupportedMediaType):
        validate_upload("fake.pdf", b"not a pdf", allowed=ALLOWED, max_bytes=10_000)
    with pytest.raises(UnsupportedMediaType):
        validate_upload("bin.txt", b"abc\x00def", allowed=ALLOWED, max_bytes=10_000)
    with pytest.raises(UnsupportedMediaType):
        validate_upload("latin.txt", "caf\xe9".encode("latin-1"), allowed=ALLOWED, max_bytes=10_000)
    with pytest.raises(UnsupportedMediaType):
        validate_upload("script.exe", b"MZ...", allowed=ALLOWED, max_bytes=10_000)
    with pytest.raises(PayloadTooLarge):
        validate_upload("big.txt", b"a" * 11, allowed=ALLOWED, max_bytes=10)
    with pytest.raises(ValidationFailed):
        validate_upload("empty.txt", b"", allowed=ALLOWED, max_bytes=10)
    assert validate_upload("ok.md", b"# hi", allowed=ALLOWED, max_bytes=10)[0] == ".md"


def test_docx_zip_bomb_and_fake_zip_are_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "0" * (5 * 1024 * 1024))  # compresses ~1000x
    with pytest.raises(UnsupportedMediaType):
        validate_upload("bomb.docx", buf.getvalue(), allowed=ALLOWED, max_bytes=10_000_000)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "not word")
    with pytest.raises(UnsupportedMediaType):
        validate_upload("notword.docx", buf.getvalue(), allowed=ALLOWED, max_bytes=10_000_000)


def test_extract_pdf_per_page() -> None:
    data = build_pdf(["First page about passwords.", "Second page about expenses."])
    doc = extract(".pdf", data)
    assert doc.page_count == 2
    assert [p.page_number for p in doc.pages] == [1, 2]
    assert "passwords" in doc.pages[0].text


def test_extract_docx_and_markdown_title() -> None:
    doc = extract(".docx", build_docx(["Retention is 35 days.", "Second paragraph."]))
    assert "35 days" in doc.full_text
    md = extract(".md", b"# My Title\n\nBody text here.")
    assert md.title == "My Title"


def test_extract_rejects_empty_text() -> None:
    with pytest.raises(ValidationFailed):
        extract(".txt", b"   \n  ")


def test_ingest_stores_metadata_and_flags_injection(container: Container, alice: Principal) -> None:
    doc = container.ingestion.ingest(alice, "../secret/policy.md", SECURITY_DOC, tags=["Security"])
    assert doc.name == "policy.md"
    assert doc.tenant_id == "tenant-a" and doc.owner_id == "alice"
    assert doc.chunk_count >= 1 and doc.tags == ["security"]
    chunks = container.documents.document_chunks("tenant-a", doc.id)
    assert all(c.document_name == "policy.md" and c.tenant_id == "tenant-a" for c in chunks)
    assert chunks[0].ingested_at is not None

    flagged = container.ingestion.ingest(alice, "vendor.md", POISONED_DOC)
    assert flagged.injection_score >= 0.5
    assert "instruction_override" in flagged.injection_families


def test_ingest_pdf_keeps_page_numbers(container: Container, alice: Principal) -> None:
    doc = container.ingestion.ingest(
        alice, "two.pdf", build_pdf(["Alpha page one text.", "Beta page two text."])
    )
    pages = [c.page_number for c in container.documents.document_chunks("tenant-a", doc.id)]
    assert pages == [1, 2]


def test_duplicate_upload_conflicts_and_replace_bumps_version(container: Container, alice: Principal) -> None:
    first = container.ingestion.ingest(alice, "p.md", SECURITY_DOC)
    with pytest.raises(ConflictError):
        container.ingestion.ingest(alice, "copy.md", SECURITY_DOC)
    second = container.ingestion.ingest(alice, "p.md", SECURITY_DOC + b"\nUpdated.", replace=True)
    assert second.id == first.id and second.version == 2


def test_viewer_cannot_upload_or_delete(container: Container, alice: Principal, carol: Principal) -> None:
    with pytest.raises(AuthorizationError):
        container.ingestion.ingest(carol, "x.md", b"hello there")
    doc = container.ingestion.ingest(alice, "x.md", b"hello there")
    with pytest.raises(AuthorizationError):
        container.ingestion.delete(carol, doc.id)


def test_delete_removes_rows_and_vectors(container: Container, alice: Principal) -> None:
    doc = container.ingestion.ingest(alice, "gone.md", SECURITY_DOC)
    container.ingestion.delete(alice, doc.id)
    assert container.documents.get(alice, doc.id) is None
    hits, _ = container.pipeline.retrieve(alice, "password length")
    assert all(h.chunk.document_id != doc.id for h in hits)
