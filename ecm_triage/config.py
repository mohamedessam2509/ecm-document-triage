"""Settings and the document-class configuration file.

The list of classes is data, not code: it lives in ``config/document_classes.json``
so a records manager can change it without touching the package.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

from .errors import ConfigError

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PACKAGE_ROOT / "config" / "document_classes.json"
DEFAULT_BASE_URL = "https://api.x.ai/v1"
DEFAULT_MODEL = "grok-4.7"
DEFAULT_API_KEY_ENV = "XAI_API_KEY"
DEFAULT_API_STYLE = "responses"
DEFAULT_STRUCTURED_OUTPUT = "json_schema"
API_STYLES = ("responses", "chat_completions")
STRUCTURED_OUTPUT_MODES = ("json_schema", "json_object", "none")
DEFAULT_MAX_INPUT_CHARS = 120_000
DEFAULT_MIN_CONFIDENCE = 0.6
DEFAULT_TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True)
class DocumentClass:
    """One value the classifier is allowed to return."""

    id: str
    description: str


@dataclass(frozen=True)
class Settings:
    """Everything that shapes a triage run, apart from the document itself."""

    classes: tuple[DocumentClass, ...]
    category_name: str = "ECM Document Triage"
    departments: tuple[str, ...] = ()
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    api_key_env: str = DEFAULT_API_KEY_ENV
    api_style: str = DEFAULT_API_STYLE
    structured_output: str = DEFAULT_STRUCTURED_OUTPUT
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    min_confidence: float = DEFAULT_MIN_CONFIDENCE
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    mode: str = "auto"

    @property
    def class_ids(self) -> tuple[str, ...]:
        return tuple(c.id for c in self.classes)

    def with_overrides(self, **overrides) -> "Settings":
        clean = {k: v for k, v in overrides.items() if v is not None}
        return replace(self, **clean)


def load_settings(
    config_path: str | Path | None = None,
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key_env: str | None = None,
    api_style: str | None = None,
    structured_output: str | None = None,
    max_input_chars: int | None = None,
    min_confidence: float | None = None,
) -> Settings:
    """Load the class list from JSON and apply command-line overrides.

    Environment variables are honoured when a value is not passed explicitly:
    ``ECM_TRIAGE_CONFIG``, ``ECM_TRIAGE_MODE``, ``ECM_TRIAGE_MODEL`` (or the older
    ``XAI_MODEL``), ``ECM_TRIAGE_BASE_URL`` (or ``XAI_BASE_URL``),
    ``ECM_TRIAGE_API_KEY_ENV``, ``ECM_TRIAGE_API_STYLE`` and
    ``ECM_TRIAGE_STRUCTURED_OUTPUT``. The xAI values are the defaults.
    """
    path = Path(
        config_path
        or os.environ.get("ECM_TRIAGE_CONFIG")
        or DEFAULT_CONFIG_PATH
    )
    if not path.exists():
        raise ConfigError(f"class configuration not found: {path}")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from exc

    classes = _parse_classes(raw, path)
    settings = Settings(
        classes=classes,
        category_name=str(raw.get("category_name") or "ECM Document Triage"),
        departments=tuple(str(d) for d in raw.get("departments", []) if str(d).strip()),
        model=model or os.environ.get("ECM_TRIAGE_MODEL") or os.environ.get("XAI_MODEL") or DEFAULT_MODEL,
        base_url=(
            base_url
            or os.environ.get("ECM_TRIAGE_BASE_URL")
            or os.environ.get("XAI_BASE_URL")
            or DEFAULT_BASE_URL
        ).rstrip("/"),
        api_key_env=api_key_env or os.environ.get("ECM_TRIAGE_API_KEY_ENV") or DEFAULT_API_KEY_ENV,
        api_style=(api_style or os.environ.get("ECM_TRIAGE_API_STYLE") or DEFAULT_API_STYLE).strip().lower(),
        structured_output=(
            structured_output
            or os.environ.get("ECM_TRIAGE_STRUCTURED_OUTPUT")
            or DEFAULT_STRUCTURED_OUTPUT
        ).strip().lower(),
        max_input_chars=int(max_input_chars or raw.get("max_input_chars") or DEFAULT_MAX_INPUT_CHARS),
        min_confidence=float(
            min_confidence if min_confidence is not None
            else raw.get("min_confidence", DEFAULT_MIN_CONFIDENCE)
        ),
        timeout_seconds=float(raw.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)),
        mode=(os.environ.get("ECM_TRIAGE_MODE") or raw.get("mode") or "auto").strip().lower(),
    )
    if settings.mode not in ("auto", "demo", "live"):
        raise ConfigError("mode must be one of: auto, demo, live")
    if settings.api_style not in API_STYLES:
        raise ConfigError(f"api_style must be one of: {', '.join(API_STYLES)}")
    if settings.structured_output not in STRUCTURED_OUTPUT_MODES:
        raise ConfigError(
            f"structured_output must be one of: {', '.join(STRUCTURED_OUTPUT_MODES)}"
        )
    return settings


def effective_mode(settings: Settings) -> str:
    """Resolve ``auto`` to demo or live, based on whether the provider key is present.

    The key is read from the environment variable named by ``settings.api_key_env``,
    so a provider other than xAI works without a code change.
    """
    if settings.mode == "demo":
        return "demo"
    if settings.mode == "live":
        return "live"
    return "live" if os.environ.get(settings.api_key_env) else "demo"


def _parse_classes(raw: dict, path: Path) -> tuple[DocumentClass, ...]:
    entries = raw.get("document_classes")
    if not isinstance(entries, list) or len(entries) < 2:
        raise ConfigError(f"{path}: 'document_classes' must be a list of at least two classes")

    parsed: list[DocumentClass] = []
    seen: set[str] = set()
    for entry in entries:
        if isinstance(entry, str):
            entry = {"id": entry, "description": ""}
        if not isinstance(entry, dict):
            raise ConfigError(f"{path}: each document class must be an object or a string")
        class_id = str(entry.get("id", "")).strip()
        if not class_id:
            raise ConfigError(f"{path}: a document class is missing its 'id'")
        if class_id in seen:
            raise ConfigError(f"{path}: duplicate document class id {class_id!r}")
        seen.add(class_id)
        parsed.append(DocumentClass(id=class_id, description=str(entry.get("description", "")).strip()))
    return tuple(parsed)
