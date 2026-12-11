from ecm_triage.mapping import build_suggested_metadata

RESULT = {
    "document_class": "Policy",
    "confidence": 0.92,
    "title": "Annual Leave Policy",
    "author": "Human Resources Department",
    "document_date": "2026-01-01",
    "department": "Human Resources",
    "retention_hint": "7 years after supersession",
    "summary": "Leave rules.",
    "keywords": ["annual leave", "carry-over"],
    "rationale": "Policy structure.",
    "needs_review": False,
}


def test_attributes_are_name_type_value_triples():
    payload = build_suggested_metadata(RESULT, "ECM Document Triage")
    assert payload["category"] == "ECM Document Triage"
    attributes = {a["name"]: a for a in payload["attributes"]}
    assert attributes["DocumentClass"]["value"] == "Policy"
    assert attributes["DocumentDate"]["type"] == "Date"
    assert attributes["ClassificationConfidence"]["type"] == "Real"
    assert attributes["ClassificationConfidence"]["value"] == 0.92
    assert attributes["Keywords"]["value"] == "annual leave; carry-over"
    assert attributes["NeedsReview"]["value"] == "No"


def test_missing_values_stay_null_for_the_importer():
    result = dict(RESULT, author=None, document_date=None)
    payload = build_suggested_metadata(result, "ECM Document Triage")
    attributes = {a["name"]: a for a in payload["attributes"]}
    assert attributes["Author"]["value"] is None
    assert attributes["DocumentDate"]["value"] is None


def test_review_flag_is_carried_into_metadata():
    payload = build_suggested_metadata(dict(RESULT, needs_review=True), "ECM Document Triage")
    attributes = {a["name"]: a for a in payload["attributes"]}
    assert attributes["NeedsReview"]["value"] == "Yes"
