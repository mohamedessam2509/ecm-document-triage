import copy

import pytest

from ecm_triage.schema import build_result_schema, validate_result

CLASSES = ["Invoice", "Policy", "Other"]

GOOD = {
    "document_class": "Invoice",
    "confidence": 0.91,
    "title": "Invoice 123",
    "author": "Northwind",
    "document_date": "2026-03-14",
    "department": "Finance",
    "retention_hint": "unknown",
    "summary": "A short summary.",
    "keywords": ["invoice", "payment"],
    "rationale": "It asks for payment.",
}


def test_schema_limits_class_to_configured_values():
    schema = build_result_schema(CLASSES)
    assert schema["properties"]["document_class"]["enum"] == CLASSES
    assert schema["additionalProperties"] is False
    assert "document_class" in schema["required"]


def test_valid_payload_is_normalised():
    result = validate_result(GOOD, CLASSES)
    assert result["document_class"] == "Invoice"
    assert result["confidence"] == 0.91
    assert result["keywords"] == ["invoice", "payment"]


def test_null_author_and_date_are_allowed():
    payload = dict(GOOD, author=None, document_date=None)
    result = validate_result(payload, CLASSES)
    assert result["author"] is None
    assert result["document_date"] is None


def test_unknown_class_is_rejected():
    payload = dict(GOOD, document_class="Receipt")
    with pytest.raises(Exception, match="not one of the configured classes"):
        validate_result(payload, CLASSES)


def test_confidence_outside_range_is_rejected():
    with pytest.raises(Exception, match="outside 0..1"):
        validate_result(dict(GOOD, confidence=1.4), CLASSES)


def test_boolean_confidence_is_rejected():
    with pytest.raises(Exception, match="confidence must be a number"):
        validate_result(dict(GOOD, confidence=True), CLASSES)


def test_missing_field_is_rejected():
    payload = copy.deepcopy(GOOD)
    del payload["summary"]
    with pytest.raises(Exception, match="missing required fields: summary"):
        validate_result(payload, CLASSES)


def test_unexpected_field_is_rejected():
    with pytest.raises(Exception, match="unexpected fields: notes"):
        validate_result(dict(GOOD, notes="hello"), CLASSES)


def test_bad_date_is_rejected():
    with pytest.raises(Exception, match="not a real date"):
        validate_result(dict(GOOD, document_date="2026-02-30"), CLASSES)


def test_duplicate_keywords_are_collapsed():
    result = validate_result(dict(GOOD, keywords=["invoice", "invoice", "vat"]), CLASSES)
    assert result["keywords"] == ["invoice", "vat"]
