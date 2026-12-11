"""FastAPI application: upload, triage, review queue and processing history."""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings, effective_mode, load_settings
from .errors import TriageError
from .service import reroute_after_review, triage_bytes, triage_path
from .store import Store

logger = logging.getLogger("ecm_triage")

PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
SAMPLES_DIR = PACKAGE_DIR.parent / "samples"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
SAMPLE_SUFFIXES = (".pdf", ".docx", ".txt", ".md")


class DecisionRequest(BaseModel):
    action: Literal["accept", "correct"]
    document_class: str | None = Field(default=None, description="Required when action is correct")
    note: str | None = Field(default=None, max_length=500)


def create_app(settings: Settings | None = None, store: Store | None = None) -> FastAPI:
    settings = settings or load_settings()
    store = store or Store(os.environ.get("ECM_TRIAGE_DB", "data/triage.db"))

    app = FastAPI(
        title="ecm-triage",
        version=__version__,
        summary="Grok-backed document triage for OpenText Content Server",
    )
    app.state.settings = settings
    app.state.store = store

    # -- processing -----------------------------------------------------
    def process_upload(doc_id: str, filename: str, data: bytes) -> None:
        store.mark_processing(doc_id)
        try:
            outcome = triage_bytes(settings, filename, data)
        except TriageError as exc:
            store.fail(doc_id, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - never lose a document silently
            logger.exception("unexpected failure while triaging %s", filename)
            store.fail(doc_id, f"unexpected error: {exc}")
            return
        store.complete(doc_id, outcome)

    def process_path(doc_id: str, path: Path) -> None:
        store.mark_processing(doc_id)
        try:
            outcome = triage_path(settings, path)
        except TriageError as exc:
            store.fail(doc_id, str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("unexpected failure while triaging %s", path)
            store.fail(doc_id, f"unexpected error: {exc}")
            return
        store.complete(doc_id, outcome)

    def ingest(data: bytes, filename: str, content_type: str | None, background: BackgroundTasks) -> dict:
        if not data:
            raise HTTPException(status_code=400, detail=f"{filename} is empty")
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"{filename} is larger than the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit",
            )
        record = store.create_document(
            filename=filename,
            content_type=content_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            mode=effective_mode(settings),
        )
        background.add_task(process_upload, record["id"], filename, data)
        return record

    # -- meta -----------------------------------------------------------
    @app.get("/api/health")
    def health() -> dict:
        mode = effective_mode(settings)
        return {
            "status": "ok",
            "version": __version__,
            "mode": mode,
            "live_available": bool(os.environ.get(settings.api_key_env)),
            "model": settings.model,
            "base_url": settings.base_url,
            "provider": {
                "base_url": settings.base_url,
                "model": settings.model,
                "api_style": settings.api_style,
                "structured_output": settings.structured_output,
                "api_key_env": settings.api_key_env,
            },
            "min_confidence": settings.min_confidence,
            "max_input_chars": settings.max_input_chars,
            "category": settings.category_name,
            "classes": [{"id": c.id, "description": c.description} for c in settings.classes],
            "stats": store.stats(),
        }

    @app.get("/api/samples")
    def samples() -> dict:
        files = sorted(p for p in SAMPLES_DIR.iterdir() if p.suffix.lower() in SAMPLE_SUFFIXES)
        return {"samples": [{"filename": p.name, "bytes": p.stat().st_size} for p in files]}

    # -- documents ------------------------------------------------------
    @app.post("/api/documents", status_code=202)
    async def upload_documents(
        background: BackgroundTasks,
        files: list[UploadFile] = File(...),
        mode: str | None = Form(default=None),
    ) -> dict:
        if mode is not None:
            mode = mode.strip().lower()
            if mode not in ("demo", "live"):
                raise HTTPException(status_code=400, detail="mode must be 'demo' or 'live'")
            if mode == "live" and not os.environ.get(settings.api_key_env):
                raise HTTPException(
                    status_code=400,
                    detail=f"live mode needs {settings.api_key_env} in the server environment",
                )
            settings.mode = mode
        created = []
        for upload in files:
            data = await upload.read()
            created.append(ingest(data, upload.filename or "upload.bin", upload.content_type, background))
        return {"documents": created}

    @app.post("/api/demo/samples", status_code=202)
    def run_samples(background: BackgroundTasks) -> dict:
        if not SAMPLES_DIR.exists():
            raise HTTPException(status_code=404, detail="no bundled samples found")
        created = []
        for path in sorted(p for p in SAMPLES_DIR.iterdir() if p.suffix.lower() in SAMPLE_SUFFIXES):
            record = store.create_document(
                filename=path.name,
                content_type=None,
                size_bytes=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                mode=effective_mode(settings),
            )
            background.add_task(process_path, record["id"], path)
            created.append(record)
        return {"documents": created}

    @app.get("/api/documents")
    def list_documents(status: str | None = None, limit: int = 50) -> dict:
        return {
            "documents": store.list(limit=max(1, min(limit, 200)), status=status),
            "stats": store.stats(),
        }

    @app.get("/api/documents/{doc_id}")
    def get_document(doc_id: str) -> dict:
        record = store.get(doc_id)
        if record is None:
            raise HTTPException(status_code=404, detail="document not found")
        return record

    @app.post("/api/documents/{doc_id}/decision")
    def decide(doc_id: str, request: DecisionRequest) -> dict:
        record = store.get(doc_id)
        if record is None:
            raise HTTPException(status_code=404, detail="document not found")
        if record["status"] != "review":
            raise HTTPException(
                status_code=409,
                detail=f"document is {record['status']}; only documents in review can be decided",
            )
        if request.action == "correct" and not request.document_class:
            raise HTTPException(status_code=400, detail="correcting a document needs a document_class")
        if request.document_class and request.document_class not in settings.class_ids:
            raise HTTPException(status_code=400, detail="unknown document_class")

        result, metadata = reroute_after_review(
            settings, record["result"] or {}, document_class=request.document_class
        )
        try:
            updated = store.decide(
                doc_id,
                action=request.action,
                document_class=request.document_class,
                note=request.note,
                result=result,
                metadata=metadata,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return updated

    # -- UI -------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
