"""Turn a PDF, DOCX or plain-text file into normalised text."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import ExtractionError

SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".txt", ".md")


@dataclass(frozen=True)
class ExtractedDocument:
    """Text pulled from one file, plus the facts we report about it."""

    path: Path
    text: str
    format: str
    page_count: int | None
    sha256: str

    @property
    def character_count(self) -> int:
        return len(self.text)


def extract(path: str | Path) -> ExtractedDocument:
    """Extract text from ``path``.

    Raises :class:`ExtractionError` when the file is missing, of an unsupported
    type, unreadable, or contains no text layer (a scanned PDF, typically).
    """
    file_path = Path(path)
    if not file_path.exists():
        raise ExtractionError(f"file not found: {file_path}")
    if file_path.is_dir():
        raise ExtractionError(f"expected a file, got a directory: {file_path}")

    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(SUPPORTED_EXTENSIONS)
        raise ExtractionError(f"unsupported file type {suffix or '(none)'}; supported: {supported}")

    digest = hashlib.sha256(file_path.read_bytes()).hexdigest()

    if suffix == ".pdf":
        text, pages = _extract_pdf(file_path)
    elif suffix == ".docx":
        text, pages = _extract_docx(file_path), None
    else:
        text, pages = _extract_plain(file_path), None

    text = _normalise(text)
    if not text.strip():
        raise ExtractionError(
            f"no text layer found in {file_path.name}; "
            "scanned PDFs and image-only documents are not supported (no OCR)"
        )
    return ExtractedDocument(
        path=file_path,
        text=text,
        format=suffix.lstrip("."),
        page_count=pages,
        sha256=digest,
    )


def _extract_pdf(path: Path) -> tuple[str, int]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ExtractionError("pypdf is required to read PDF files") from exc

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001 - pypdf raises many types
                raise ExtractionError(f"{path.name} is password protected") from exc
        pages = [(page.extract_text() or "") for page in reader.pages]
    except ExtractionError:
        raise
    except Exception as exc:  # noqa: BLE001 - pypdf raises many types
        raise ExtractionError(f"could not read PDF {path.name}: {exc}") from exc
    return "\n\n".join(pages), len(pages)


def _extract_docx(path: Path) -> str:
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ExtractionError("python-docx is required to read DOCX files") from exc

    try:
        document = Document(str(path))
    except Exception as exc:  # noqa: BLE001 - python-docx raises many types
        raise ExtractionError(f"could not read DOCX {path.name}: {exc}") from exc

    blocks: list[str] = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                blocks.append(" | ".join(cells))
    return "\n".join(blocks)


def _extract_plain(path: Path) -> str:
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            raise ExtractionError(f"could not read {path.name}: {exc}") from exc
    raise ExtractionError(f"could not decode {path.name} as text")


def _normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
