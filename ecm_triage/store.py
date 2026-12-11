"""SQLite-backed document store: processing history and the review queue."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id            TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    filename      TEXT NOT NULL,
    content_type  TEXT,
    size_bytes    INTEGER,
    sha256        TEXT NOT NULL,
    status        TEXT NOT NULL,
    mode          TEXT NOT NULL,
    model         TEXT,
    document_class TEXT,
    confidence    REAL,
    needs_review  INTEGER NOT NULL DEFAULT 0,
    result_json   TEXT,
    metadata_json TEXT,
    source_json   TEXT,
    warnings_json TEXT,
    usage_json    TEXT,
    error         TEXT,
    review_json   TEXT
);
CREATE INDEX IF NOT EXISTS documents_status_idx ON documents (status);
CREATE INDEX IF NOT EXISTS documents_created_idx ON documents (created_at DESC);
"""

DECIDABLE_STATUSES = ("review",)
JSON_COLUMNS = {
    "result_json": "result",
    "metadata_json": "metadata",
    "source_json": "source",
    "warnings_json": "warnings",
    "usage_json": "usage",
    "review_json": "review",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    """Thread-safe-enough store for a single-process service."""

    def __init__(self, path: str | Path = "data/triage.db"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # -- writes ---------------------------------------------------------
    def create_document(
        self,
        *,
        filename: str,
        content_type: str | None,
        size_bytes: int,
        sha256: str,
        mode: str,
    ) -> dict:
        doc_id = f"doc_{uuid.uuid4().hex[:12]}"
        now = _now()
        with self._lock:
            self._conn.execute(
                """INSERT INTO documents
                   (id, created_at, updated_at, filename, content_type, size_bytes,
                    sha256, status, mode)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?)""",
                (doc_id, now, now, filename, content_type, size_bytes, sha256, mode),
            )
            self._conn.commit()
        return self.get(doc_id)

    def mark_processing(self, doc_id: str) -> None:
        self._update(doc_id, status="processing", error=None)

    def complete(self, doc_id: str, outcome) -> None:
        self._update(
            doc_id,
            status=outcome.status,
            model=outcome.model,
            mode=outcome.mode,
            document_class=outcome.result.get("document_class"),
            confidence=outcome.result.get("confidence"),
            needs_review=int(bool(outcome.result.get("needs_review"))),
            result_json=json.dumps(outcome.result, ensure_ascii=False),
            metadata_json=json.dumps(outcome.metadata, ensure_ascii=False),
            source_json=json.dumps(outcome.source, ensure_ascii=False),
            warnings_json=json.dumps(outcome.warnings, ensure_ascii=False),
            usage_json=json.dumps(outcome.usage, ensure_ascii=False),
        )

    def fail(self, doc_id: str, message: str) -> None:
        self._update(doc_id, status="failed", error=message)

    def decide(
        self,
        doc_id: str,
        *,
        action: str,
        document_class: str | None = None,
        note: str | None = None,
        result: dict | None = None,
        metadata: dict | None = None,
    ) -> dict:
        record = self.get(doc_id)
        if record is None:
            raise KeyError(doc_id)
        if record["status"] not in DECIDABLE_STATUSES:
            raise ValueError(f"document {doc_id} is {record['status']}, not in review")
        final_class = document_class or record["document_class"]
        review = {
            "action": action,
            "document_class": final_class,
            "previous_class": record["document_class"],
            "note": (note or "").strip() or None,
            "decided_at": _now(),
        }
        fields = {
            "status": "accepted" if action == "accept" else "corrected",
            "document_class": final_class,
            "needs_review": 0,
            "review_json": json.dumps(review, ensure_ascii=False),
        }
        if result is not None:
            fields["result_json"] = json.dumps(result, ensure_ascii=False)
        if metadata is not None:
            fields["metadata_json"] = json.dumps(metadata, ensure_ascii=False)
        self._update(doc_id, **fields)
        return self.get(doc_id)

    # -- reads ----------------------------------------------------------
    def get(self, doc_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return _row_to_dict(row) if row else None

    def list(self, *, limit: int = 50, status: str | None = None) -> list[dict]:
        query = "SELECT * FROM documents"
        params: list = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_row_to_dict(row) for row in rows]

    def stats(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM documents GROUP BY status"
            ).fetchall()
            total = self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        counts = {row["status"]: row["n"] for row in rows}
        return {"total": total, "by_status": counts, "review_queue": counts.get("review", 0)}

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM documents")
            self._conn.commit()

    # -- internals ------------------------------------------------------
    def _update(self, doc_id: str, **fields) -> None:
        if not fields:
            return
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = list(fields.values()) + [doc_id]
        with self._lock:
            self._conn.execute(f"UPDATE documents SET {assignments} WHERE id = ?", values)
            self._conn.commit()


def _row_to_dict(row: sqlite3.Row) -> dict:
    record = dict(row)
    for column, key in JSON_COLUMNS.items():
        raw = record.pop(column, None)
        record[key] = json.loads(raw) if raw else ([] if key in ("warnings",) else None)
    record["needs_review"] = bool(record.get("needs_review"))
    return record
