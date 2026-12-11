from pathlib import Path

import pytest

from ecm_triage.config import load_settings
from ecm_triage.errors import FixtureNotFound
from ecm_triage.prompt import SYSTEM_PROMPT, build_user_prompt
from ecm_triage.service import reroute_after_review, triage_bytes, triage_path

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture
def settings():
    return load_settings().with_overrides(mode="demo")


def test_confident_document_is_classified(settings):
    outcome = triage_path(settings, SAMPLES / "invoice_northwind_2026_0417.pdf")
    assert outcome.mode == "demo"
    assert outcome.status == "classified"
    assert outcome.result["document_class"] == "Invoice"
    assert outcome.result["needs_review"] is False
    attributes = {a["name"]: a["value"] for a in outcome.metadata["attributes"]}
    assert attributes["DocumentClass"] == "Invoice"
    assert attributes["NeedsReview"] == "No"


def test_low_confidence_document_goes_to_review(settings):
    outcome = triage_path(settings, SAMPLES / "facilities_visit_notes.txt")
    assert outcome.status == "review"
    assert outcome.result["needs_review"] is True
    assert any("below the" in warning for warning in outcome.warnings)


def test_threshold_is_configurable(settings):
    strict = settings.with_overrides(min_confidence=0.95)
    outcome = triage_path(strict, SAMPLES / "hr_leave_policy.docx")
    assert outcome.status == "review"


def test_prompt_states_the_configured_threshold(settings):
    strict = settings.with_overrides(min_confidence=0.85)
    prompt = build_user_prompt("document text", strict, "note.txt")
    assert "Confidence below 0.85" in prompt
    assert "0.6" not in SYSTEM_PROMPT


def test_unknown_document_in_demo_mode_raises(settings, tmp_path):
    path = tmp_path / "unrecorded.txt"
    path.write_text("A document with no recorded response.\n", encoding="utf-8")
    with pytest.raises(FixtureNotFound, match="no recorded response"):
        triage_path(settings, path)


def test_long_documents_are_truncated_with_a_warning(settings):
    small = settings.with_overrides(max_input_chars=50)
    outcome = triage_path(small, SAMPLES / "hr_leave_policy.docx")
    assert outcome.source["truncated"] is True
    assert any("truncated" in warning for warning in outcome.warnings)


def test_uploaded_bytes_follow_the_same_path(settings):
    data = (SAMPLES / "invoice_northwind_2026_0417.pdf").read_bytes()
    outcome = triage_bytes(settings, "upload.pdf", data)
    assert outcome.status == "classified"
    assert outcome.source["filename"] == "upload.pdf"


def test_review_decision_rebuilds_metadata(settings):
    outcome = triage_path(settings, SAMPLES / "facilities_visit_notes.txt")
    result, metadata = reroute_after_review(
        settings, outcome.result, document_class="Technical Document"
    )
    attributes = {a["name"]: a["value"] for a in metadata["attributes"]}
    assert result["document_class"] == "Technical Document"
    assert result["needs_review"] is False
    assert attributes["DocumentClass"] == "Technical Document"
    assert attributes["NeedsReview"] == "No"


def test_review_decision_rejects_unknown_class(settings):
    outcome = triage_path(settings, SAMPLES / "facilities_visit_notes.txt")
    with pytest.raises(ValueError, match="unknown document class"):
        reroute_after_review(settings, outcome.result, document_class="Receipt")
