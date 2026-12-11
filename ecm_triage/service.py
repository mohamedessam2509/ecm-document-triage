"""The triage pipeline: extract, classify, validate, map, route for review."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import extract as extract_mod
from .config import Settings, effective_mode
from .errors import ProviderError
from .fixtures import load_fixture
from .provider import ProviderClient
from .mapping import build_suggested_metadata
from .prompt import SYSTEM_PROMPT, build_user_prompt
from .schema import build_result_schema, coerce_payload, validate_result

SCHEMA_NAME = "document_triage"

STATUS_CLASSIFIED = "classified"
STATUS_REVIEW = "review"


@dataclass
class TriageOutcome:
    """Everything one document produced."""

    result: dict
    metadata: dict
    status: str
    source: dict
    model: str
    mode: str
    warnings: list[str] = field(default_factory=list)
    usage: dict = field(default_factory=dict)


def triage_path(
    settings: Settings,
    path: str | Path,
    *,
    mode: str | None = None,
    client: ProviderClient | None = None,
) -> TriageOutcome:
    """Triage a file already on disk."""
    document = extract_mod.extract(path)
    return _classify(
        settings,
        document,
        filename=Path(path).name,
        mode=mode,
        client=client,
    )


def triage_bytes(
    settings: Settings,
    filename: str,
    data: bytes,
    *,
    mode: str | None = None,
    client: ProviderClient | None = None,
) -> TriageOutcome:
    """Triage an uploaded file held in memory.

    The bytes are written to a temporary file so that extraction has one code
    path for uploads and for files on disk.
    """
    suffix = Path(filename).suffix.lower()
    with tempfile.NamedTemporaryFile(suffix=suffix) as handle:
        handle.write(data)
        handle.flush()
        document = extract_mod.extract(handle.name)
    return _classify(settings, document, filename=filename, mode=mode, client=client)


def _classify(
    settings: Settings,
    document: extract_mod.ExtractedDocument,
    *,
    filename: str,
    mode: str | None,
    client: ProviderClient | None,
) -> TriageOutcome:
    resolved_mode = (mode or effective_mode(settings)).lower()
    if resolved_mode not in ("demo", "live"):
        raise ValueError(f"unknown mode {resolved_mode!r}")

    warnings: list[str] = []
    text = document.text
    truncated = len(text) > settings.max_input_chars
    if truncated:
        text = text[: settings.max_input_chars]
        warnings.append(
            f"document truncated to {settings.max_input_chars} characters before classification"
        )

    if resolved_mode == "demo":
        fixture = load_fixture(document.sha256)
        raw = fixture["result"]
        usage: dict = {}
        model = str(fixture.get("model") or settings.model)
        warnings.append(
            "demo mode: result replayed from a bundled recorded response, not a live API call"
        )
    else:
        if client is None:
            client = ProviderClient.from_settings(settings)
        raw, usage = client.classify(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=build_user_prompt(text, settings, filename),
            schema=build_result_schema(settings.class_ids),
            schema_name=SCHEMA_NAME,
        )
        model = client.model
        if client.degraded:
            raw = coerce_payload(raw)
            warnings.extend(client.warnings)

    result = validate_result(raw, settings.class_ids)
    result["needs_review"] = result["confidence"] < settings.min_confidence
    if result["needs_review"]:
        warnings.append(
            f"confidence {result['confidence']:.2f} is below the "
            f"{settings.min_confidence:.2f} threshold, so the document went to review"
        )

    status = STATUS_REVIEW if result["needs_review"] else STATUS_CLASSIFIED
    metadata = build_suggested_metadata(result, settings.category_name)

    source = {
        "filename": filename,
        "format": document.format,
        "pages": document.page_count,
        "characters": document.character_count,
        "sha256": document.sha256,
        "truncated": truncated,
    }
    return TriageOutcome(
        result=result,
        metadata=metadata,
        status=status,
        source=source,
        model=model,
        mode=resolved_mode,
        warnings=warnings,
        usage=usage,
    )


def reroute_after_review(
    settings: Settings,
    result: dict,
    *,
    document_class: str | None = None,
) -> tuple[dict, dict]:
    """Apply a reviewer's decision to a stored result and rebuild the metadata."""
    if document_class:
        if document_class not in settings.class_ids:
            raise ValueError(f"unknown document class {document_class!r}")
        result = dict(result)
        result["document_class"] = document_class
    result = dict(result)
    result["needs_review"] = False
    return result, build_suggested_metadata(result, settings.category_name)
