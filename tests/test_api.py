from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ecm_triage.api import create_app
from ecm_triage.config import load_settings
from ecm_triage.store import Store

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
INVOICE = SAMPLES / "invoice_northwind_2026_0417.pdf"
NOTES = SAMPLES / "facilities_visit_notes.txt"


@pytest.fixture
def client(tmp_path):
    settings = load_settings().with_overrides(mode="demo")
    store = Store(tmp_path / "test.db")
    return TestClient(create_app(settings, store))


def upload(client, path: Path, name: str | None = None):
    with path.open("rb") as handle:
        response = client.post(
            "/api/documents",
            files=[("files", (name or path.name, handle, "application/octet-stream"))],
        )
    assert response.status_code == 202, response.text
    doc_id = response.json()["documents"][0]["id"]
    return client.get(f"/api/documents/{doc_id}").json()


def test_health_reports_mode_and_classes(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["mode"] == "demo"
    assert body["live_available"] is False
    assert any(c["id"] == "Invoice" for c in body["classes"])


def test_uploaded_invoice_is_classified(client):
    record = upload(client, INVOICE)
    assert record["status"] == "classified"
    assert record["result"]["document_class"] == "Invoice"
    attributes = {a["name"]: a["value"] for a in record["metadata"]["attributes"]}
    assert attributes["DocumentClass"] == "Invoice"


def test_low_confidence_document_lands_in_review_and_can_be_accepted(client):
    record = upload(client, NOTES)
    assert record["status"] == "review"
    assert client.get("/api/health").json()["stats"]["review_queue"] == 1

    decision = client.post(
        f"/api/documents/{record['id']}/decision",
        json={"action": "accept", "note": "checked by records clerk"},
    )
    assert decision.status_code == 200, decision.text
    updated = decision.json()
    assert updated["status"] == "accepted"
    assert updated["review"]["action"] == "accept"
    assert updated["result"]["needs_review"] is False
    attributes = {a["name"]: a["value"] for a in updated["metadata"]["attributes"]}
    assert attributes["NeedsReview"] == "No"


def test_correction_replaces_the_class(client):
    record = upload(client, NOTES)
    decision = client.post(
        f"/api/documents/{record['id']}/decision",
        json={"action": "correct", "document_class": "Technical Document"},
    )
    assert decision.status_code == 200, decision.text
    updated = decision.json()
    assert updated["status"] == "corrected"
    assert updated["document_class"] == "Technical Document"
    attributes = {a["name"]: a["value"] for a in updated["metadata"]["attributes"]}
    assert attributes["DocumentClass"] == "Technical Document"


def test_correction_needs_a_class(client):
    record = upload(client, NOTES)
    response = client.post(f"/api/documents/{record['id']}/decision", json={"action": "correct"})
    assert response.status_code == 400


def test_documents_outside_review_cannot_be_decided(client):
    record = upload(client, INVOICE)
    response = client.post(f"/api/documents/{record['id']}/decision", json={"action": "accept"})
    assert response.status_code == 409


def test_unknown_document_fails_with_a_clear_message(client, tmp_path):
    path = tmp_path / "unrecorded.txt"
    path.write_text("Nothing recorded for this one.\n", encoding="utf-8")
    record = upload(client, path)
    assert record["status"] == "failed"
    assert "no recorded response" in record["error"]


def test_demo_samples_batch_routes_one_document_to_review(client):
    response = client.post("/api/demo/samples")
    assert response.status_code == 202
    assert len(response.json()["documents"]) == 3

    listing = client.get("/api/documents?limit=10").json()
    statuses = sorted(doc["status"] for doc in listing["documents"])
    assert statuses == ["classified", "classified", "review"]
    assert listing["stats"]["review_queue"] == 1


def test_missing_document_returns_404(client):
    assert client.get("/api/documents/doc_missing").status_code == 404
