"""Recorded model responses used by demo mode.

Fixtures are keyed by the SHA-256 of the document bytes, so a demo run only
succeeds for the exact files they were recorded against. They are hand-checked
outputs bundled with the repository, not live model calls, and every response
that uses one is marked ``"mode": "demo"``.
"""

from __future__ import annotations

import json
from pathlib import Path

from .errors import FixtureNotFound

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "samples" / "fixtures"


def fixture_path(sha256: str, directory: Path | None = None) -> Path:
    base = directory or FIXTURE_DIR
    return base / f"{sha256}.json"


def load_fixture(sha256: str, directory: Path | None = None) -> dict:
    path = fixture_path(sha256, directory)
    if not path.exists():
        raise FixtureNotFound(
            "demo mode has no recorded response for this document "
            f"(sha256 {sha256[:12]}...); upload one of the bundled samples or run with live mode"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FixtureNotFound(f"fixture {path.name} is not valid JSON: {exc}") from exc
    if "result" not in data:
        raise FixtureNotFound(f"fixture {path.name} has no 'result' object")
    return data
