"""Map a validated triage result onto an OpenText Content Server category import.

Content Server categories are made of named attributes with a data type, and a
category import is a set of name/type/value triples. The attribute names below
are a convention, not a fixed schema: rename them to match the category you
actually define in Content Server. ``None`` means "leave this attribute unset
on import" rather than "write an empty value".
"""

from __future__ import annotations


def build_suggested_metadata(result: dict, category_name: str) -> dict:
    """Build the import payload from an already validated result."""
    attributes = [
        {"name": "DocumentClass", "type": "Text", "value": result["document_class"]},
        {"name": "DocumentTitle", "type": "Text", "value": result["title"]},
        {"name": "DocumentDate", "type": "Date", "value": result["document_date"]},
        {"name": "Author", "type": "Text", "value": result["author"]},
        {"name": "Department", "type": "Text", "value": result["department"]},
        {"name": "RetentionHint", "type": "Text", "value": result["retention_hint"]},
        {
            "name": "ClassificationConfidence",
            "type": "Real",
            "value": result["confidence"],
        },
        {"name": "Keywords", "type": "Text", "value": "; ".join(result["keywords"])},
        {"name": "Summary", "type": "Text", "value": result["summary"]},
        {
            "name": "NeedsReview",
            "type": "Text",
            "value": "Yes" if result.get("needs_review") else "No",
        },
    ]
    return {"category": category_name, "attributes": attributes}
