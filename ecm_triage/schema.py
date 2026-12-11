"""The JSON contract between this tool and the model.

The same schema object is sent to the xAI Responses API as ``text.format`` and
used again to validate what comes back, so a provider that ignores the schema
still cannot get past the boundary.
"""

from __future__ import annotations

import datetime as _dt
import re

from .errors import SchemaError

MAX_TITLE = 300
MAX_AUTHOR = 200
MAX_DEPARTMENT = 120
MAX_RETENTION_HINT = 200
MAX_SUMMARY = 600
MAX_KEYWORD = 64
MAX_KEYWORDS = 8
MAX_RATIONALE = 300

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

REQUIRED_FIELDS = (
    "document_class",
    "confidence",
    "title",
    "author",
    "document_date",
    "department",
    "retention_hint",
    "summary",
    "keywords",
    "rationale",
)


def _nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


def build_result_schema(class_ids) -> dict:
    """Build the JSON Schema sent to the model for one triage call."""
    class_ids = list(class_ids)
    if len(class_ids) < 2:
        raise ValueError("at least two document classes are required")
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(REQUIRED_FIELDS),
        "properties": {
            "document_class": {
                "type": "string",
                "enum": class_ids,
                "description": "Exactly one id from the configured class list.",
            },
            "confidence": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "How sure the classification is, 0 to 1.",
            },
            "title": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_TITLE,
                "description": "The document's own title if it has one, otherwise a short descriptive title.",
            },
            "author": _nullable(
                {
                    "type": "string",
                    "maxLength": MAX_AUTHOR,
                    "description": "Person or organisation that issued the document; null if not stated.",
                }
            ),
            "document_date": _nullable(
                {
                    "type": "string",
                    "format": "date",
                    "description": "The document's own date as YYYY-MM-DD; null if not stated.",
                }
            ),
            "department": _nullable(
                {
                    "type": "string",
                    "maxLength": MAX_DEPARTMENT,
                    "description": "Owning department, chosen from the suggested list when one fits.",
                }
            ),
            "retention_hint": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_RETENTION_HINT,
                "description": "A retention suggestion based only on what the document says, or 'unknown'.",
            },
            "summary": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_SUMMARY,
                "description": "Two or three sentences a records clerk could act on.",
            },
            "keywords": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_KEYWORDS,
                "items": {"type": "string", "maxLength": MAX_KEYWORD},
            },
            "rationale": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_RATIONALE,
                "description": "One line on why this class was chosen.",
            },
        },
    }


def coerce_payload(payload) -> dict:
    """Tidy up a payload from a provider that did not honour the schema.

    Fields outside the contract are dropped and the nullable fields a loose
    model tends to omit are set to null. Required text fields are never
    invented, so a genuinely incomplete answer still fails validation.
    """
    if not isinstance(payload, dict):
        return payload
    cleaned = {key: value for key, value in payload.items() if key in REQUIRED_FIELDS}
    for field in ("author", "document_date", "department"):
        cleaned.setdefault(field, None)
    return cleaned


def validate_result(payload, class_ids) -> dict:
    """Validate and normalise a model payload. Raises :class:`SchemaError`."""
    class_ids = list(class_ids)
    if not isinstance(payload, dict):
        raise SchemaError(f"expected a JSON object, got {type(payload).__name__}")

    missing = [f for f in REQUIRED_FIELDS if f not in payload]
    if missing:
        raise SchemaError("missing required fields: " + ", ".join(missing))
    unexpected = sorted(set(payload) - set(REQUIRED_FIELDS))
    if unexpected:
        raise SchemaError("unexpected fields: " + ", ".join(unexpected))

    document_class = _text(payload["document_class"], "document_class", 1, 120)
    if document_class not in class_ids:
        raise SchemaError(
            f"document_class {document_class!r} is not one of the configured classes"
        )

    confidence = payload["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise SchemaError("confidence must be a number between 0 and 1")
    confidence = float(confidence)
    if not 0.0 <= confidence <= 1.0:
        raise SchemaError(f"confidence {confidence} is outside 0..1")

    keywords = payload["keywords"]
    if not isinstance(keywords, list):
        raise SchemaError("keywords must be a list of strings")
    cleaned: list[str] = []
    for item in keywords:
        word = _text(item, "keyword", 1, MAX_KEYWORD)
        if word not in cleaned:
            cleaned.append(word)
    if not cleaned:
        raise SchemaError("keywords must contain at least one entry")
    if len(cleaned) > MAX_KEYWORDS:
        raise SchemaError(f"keywords has {len(cleaned)} entries, the limit is {MAX_KEYWORDS}")

    return {
        "document_class": document_class,
        "confidence": round(confidence, 4),
        "title": _text(payload["title"], "title", 1, MAX_TITLE),
        "author": _optional_text(payload["author"], "author", MAX_AUTHOR),
        "document_date": _optional_date(payload["document_date"]),
        "department": _optional_text(payload["department"], "department", MAX_DEPARTMENT),
        "retention_hint": _text(payload["retention_hint"], "retention_hint", 1, MAX_RETENTION_HINT),
        "summary": _text(payload["summary"], "summary", 1, MAX_SUMMARY),
        "keywords": cleaned,
        "rationale": _text(payload["rationale"], "rationale", 1, MAX_RATIONALE),
    }


def _text(value, field: str, min_length: int, max_length: int) -> str:
    if not isinstance(value, str):
        raise SchemaError(f"{field} must be a string")
    text = value.strip()
    if len(text) < min_length:
        raise SchemaError(f"{field} is empty")
    if len(text) > max_length:
        raise SchemaError(f"{field} is {len(text)} characters, the limit is {max_length}")
    return text


def _optional_text(value, field: str, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SchemaError(f"{field} must be a string or null")
    text = value.strip()
    if not text:
        return None
    if len(text) > max_length:
        raise SchemaError(f"{field} is {len(text)} characters, the limit is {max_length}")
    return text


def _optional_date(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SchemaError("document_date must be a YYYY-MM-DD string or null")
    text = value.strip()
    if not text:
        return None
    if not _DATE_RE.match(text):
        raise SchemaError(f"document_date {text!r} is not in YYYY-MM-DD form")
    try:
        _dt.date.fromisoformat(text)
    except ValueError as exc:
        raise SchemaError(f"document_date {text!r} is not a real date") from exc
    return text
