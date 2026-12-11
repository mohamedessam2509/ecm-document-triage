from pathlib import Path

import pytest

from ecm_triage import extract as extract_mod
from ecm_triage.errors import ExtractionError

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def test_pdf_text_is_extracted():
    document = extract_mod.extract(SAMPLES / "invoice_northwind_2026_0417.pdf")
    assert document.format == "pdf"
    assert document.page_count == 1
    assert "INV-2026-0417" in document.text
    assert "Northwind" in document.text
    assert len(document.sha256) == 64


def test_docx_text_includes_paragraphs_and_tables(tmp_path):
    from docx import Document

    source = Document()
    source.add_heading("Annual Leave Policy", level=1)
    source.add_paragraph("Leave is retained for seven years after supersession.")
    table = source.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Entitlement"
    table.cell(0, 1).text = "21 working days"
    table.cell(1, 0).text = "Carry-over"
    table.cell(1, 1).text = "5 days"
    path = tmp_path / "policy.docx"
    source.save(path)

    document = extract_mod.extract(path)
    assert document.format == "docx"
    assert "Annual Leave Policy" in document.text
    assert "seven years after supersession" in document.text
    assert "21 working days" in document.text
    assert document.page_count is None


def test_plain_text_is_read():
    document = extract_mod.extract(SAMPLES / "facilities_visit_notes.txt")
    assert document.format == "txt"
    assert "walk-through" in document.text


def test_missing_file_raises():
    with pytest.raises(ExtractionError, match="file not found"):
        extract_mod.extract(SAMPLES / "does-not-exist.pdf")


def test_unsupported_extension_raises(tmp_path):
    path = tmp_path / "spreadsheet.csv"
    path.write_text("a,b,c\n", encoding="utf-8")
    with pytest.raises(ExtractionError, match="unsupported file type"):
        extract_mod.extract(path)


def test_document_without_text_raises(tmp_path):
    path = tmp_path / "blank.txt"
    path.write_text("   \n\n  ", encoding="utf-8")
    with pytest.raises(ExtractionError, match="no text layer"):
        extract_mod.extract(path)
