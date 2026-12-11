"""Command-line entry point: triage one file and print the JSON result."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import load_settings
from .errors import (
    ConfigError,
    ExtractionError,
    FixtureNotFound,
    ProviderError,
    SchemaError,
    TriageError,
)
from .service import triage_path

EXIT_CODES = {
    ExtractionError: 2,
    ConfigError: 2,
    FixtureNotFound: 2,
    ProviderError: 3,
    SchemaError: 4,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ecm-triage",
        description=(
            "Classify a document with an OpenAI-compatible model endpoint "
            "(xAI Grok by default) and emit Content Server metadata."
        ),
    )
    parser.add_argument("document", help="path to a PDF, DOCX, TXT or MD file")
    parser.add_argument("--demo", action="store_true", help="replay a bundled recorded response, no API key needed")
    parser.add_argument("--output", "-o", help="also write the JSON result to this path")
    parser.add_argument("--config", help="path to a class configuration JSON file")
    parser.add_argument("--model", help="model name for the configured provider (default: grok-4.7)")
    parser.add_argument("--base-url", help="provider base URL (default: https://api.x.ai/v1)")
    parser.add_argument(
        "--api-key-env", help="environment variable holding the provider key (default: XAI_API_KEY)"
    )
    parser.add_argument(
        "--api-style",
        choices=["responses", "chat_completions"],
        help="request shape the endpoint speaks (default: responses)",
    )
    parser.add_argument(
        "--structured-output",
        choices=["json_schema", "json_object", "none"],
        help="how hard to ask for structured output (default: json_schema)",
    )
    parser.add_argument("--max-input-chars", type=int, help="truncate document text before classification")
    parser.add_argument("--min-confidence", type=float, help="confidence below this goes to review")
    parser.add_argument("--version", action="version", version=f"ecm-triage {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(
            args.config,
            model=args.model,
            base_url=args.base_url,
            api_key_env=args.api_key_env,
            api_style=args.api_style,
            structured_output=args.structured_output,
            max_input_chars=args.max_input_chars,
            min_confidence=args.min_confidence,
        )
        outcome = triage_path(settings, args.document, mode="demo" if args.demo else None)
    except TriageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CODES.get(type(exc), 1)

    payload = {
        "schema_version": 1,
        "mode": outcome.mode,
        "model": outcome.model,
        "source": outcome.source,
        "warnings": outcome.warnings,
        "result": outcome.result,
        "suggested_metadata": outcome.metadata,
    }
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
