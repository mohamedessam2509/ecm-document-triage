# ecm-document-triage

Document triage for OpenText Content Server: Grok reads a PDF or DOCX, decides what the document is, and returns the metadata a Content Server category import expects. Anything the model is not sure about goes to a review queue instead of being filed automatically.

![tests](https://github.com/mohamedessam2509/ecm-document-triage/actions/workflows/tests.yml/badge.svg)

## The problem

Enterprise content systems collect documents faster than anyone can describe them. A Content Server administrator ends up with a folder of invoices, contracts, policies and half-finished notes, and the classification and category metadata get filled in by hand, late, or not at all. Records management then depends on whoever remembers what the file was.

This project does the first pass. It reads the text, asks Grok for a structured answer against a fixed class list, validates that answer, and turns it into a Content Server category payload. Low-confidence documents are held for a person to accept or correct, and that decision is stored with the document.

## What it does

1. **Extract** text from PDF (`pypdf`), DOCX (`python-docx`, including tables) or plain text. A document with no text layer is rejected with a clear message rather than classified as noise.
2. **Classify** with an OpenAI-compatible model endpoint, xAI Grok by default (`grok-4.7`), using a JSON Schema in `text.format`, so the reply is structured rather than parsed out of prose.
3. **Validate** the reply against the same schema and the same class list, independently of the provider.
4. **Map** the result to a Content Server category payload of `name` / `type` / `value` attributes.
5. **Route**: at or above the confidence threshold the document is `classified`; below it the document is `review` and waits for a person.
6. **Review**: a clerk accepts the classification or corrects the class. The decision, the previous class and the note are kept with the document.

## Architecture

```mermaid
flowchart LR
    U[Browser] -->|upload PDF/DOCX| A[FastAPI service]
    A --> Q[(SQLite: documents, history, review queue)]
    A --> B[Text extraction<br/>pypdf / python-docx]
    B --> C{Mode}
    C -->|live| D[Model endpoint<br/>xAI Grok by default<br/>JSON schema]
    C -->|demo| E[Bundled recorded responses<br/>keyed by file SHA-256]
    D --> F[Schema validation]
    E --> F
    F --> G[Content Server category mapping]
    G --> H{confidence >= threshold}
    H -->|yes| I[classified]
    H -->|no| J[review queue]
    J -->|accept / correct| K[accepted / corrected<br/>audit entry stored]
```

The service is a single Python process with a SQLite file. That is deliberate: it is small enough to run next to a Content Server instance and easy to read end to end. Swapping SQLite for Postgres or Content Server's own database is a `store.py` change, not a rewrite.

## Mapping to OpenText Content Server

A Content Server category is a named set of attributes with data types, and a category import is the set of values for those attributes. The triage result becomes:

| Attribute | Type | Source |
| --- | --- | --- |
| `DocumentClass` | Text | model classification, restricted to the configured class list |
| `DocumentTitle` | Text | the document's own title, or a short descriptive title |
| `DocumentDate` | Date | the document's own date as `YYYY-MM-DD`, `null` if it states none |
| `Author` | Text | issuing person or organisation, `null` if not stated |
| `Department` | Text | owning department, from the configured suggestions |
| `RetentionHint` | Text | what the document says about retention, or `unknown` |
| `ClassificationConfidence` | Real | the model's confidence, 0 to 1 |
| `Keywords` | Text | semicolon separated, because Content Server attributes are scalar |
| `Summary` | Text | two or three sentences for the clerk |
| `NeedsReview` | Text | `Yes` / `No`, the review state at the time of mapping |

`null` means leave the attribute unset at import rather than writing an empty value. Attribute names are a convention, not a fixed schema: rename them to match the category you define in Content Server. The payload looks like this (real output, see below):

```json
{
  "category": "ECM Document Triage",
  "attributes": [
    {"name": "DocumentClass", "type": "Text", "value": "Invoice"},
    {"name": "DocumentDate", "type": "Date", "value": "2026-03-14"},
    {"name": "ClassificationConfidence", "type": "Real", "value": 0.96},
    {"name": "Keywords", "type": "Text", "value": "invoice; northwind industrial supply; procurement"},
    {"name": "NeedsReview", "type": "Text", "value": "No"}
  ]
}
```

The tool produces the payload. It does not call a Content Server import API, because that endpoint, its authentication and its category definition belong to your installation.

## Quick start (demo mode, no API key)

```bash
docker compose up --build
```

Open <http://localhost:8000>, click **Load demo samples**. Three documents are processed with recorded responses: the invoice and the HR policy are classified, the walk-through notes land in the review queue at 0.38 confidence. Accept or correct the notes to see the review path.

Without Docker:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
ECM_TRIAGE_MODE=demo uvicorn ecm_triage.api:app --port 8000
```

Demo mode is the default when the provider API key is unset. It only answers for documents whose bytes match a bundled fixture (the three files in `samples/`), so it cannot pretend to classify something it has never seen: an unknown file fails with `demo mode has no recorded response for this document`. Every demo response is labelled `"mode": "demo"` and carries a warning that it is a recorded response, not a live model call.

## Live mode (xAI Grok is the default)

```bash
export XAI_API_KEY=xai-...
ECM_TRIAGE_MODE=live uvicorn ecm_triage.api:app --port 8000
```

- Endpoint: `POST https://api.x.ai/v1/responses` (checked against the xAI developer docs on 2026-12-11, [docs.x.ai/docs/api-reference](https://docs.x.ai/docs/api-reference)).
- Model: `grok-4.7` by default, the current flagship in the model list at [docs.x.ai/docs/models](https://docs.x.ai/docs/models). Change it with `ECM_TRIAGE_MODEL` or `--model`.
- Structured output: `text.format` with `{"type": "json_schema", ...}`, documented at [docs.x.ai/docs/guides/structured-outputs](https://docs.x.ai/docs/guides/structured-outputs).
- Transient failures (429, 5xx, connection errors) are retried with backoff, honouring `Retry-After`.

### Run it live with any compatible provider

The client is not tied to xAI. Point it at any endpoint that speaks the OpenAI
chat-completions or responses shape:

```bash
export ECM_TRIAGE_BASE_URL=https://your-endpoint.example/v1
export ECM_TRIAGE_MODEL=your-model-name
export ECM_TRIAGE_API_KEY_ENV=YOUR_PROVIDER_API_KEY  # name of the variable holding the key
export YOUR_PROVIDER_API_KEY=...                     # the key itself
export ECM_TRIAGE_API_STYLE=chat_completions         # or responses (default)
ECM_TRIAGE_MODE=live uvicorn ecm_triage.api:app --port 8000
```

| Setting | Env var | CLI flag | Default |
| --- | --- | --- | --- |
| Base URL | `ECM_TRIAGE_BASE_URL` | `--base-url` | `https://api.x.ai/v1` |
| Model | `ECM_TRIAGE_MODEL` | `--model` | `grok-4.7` |
| Key variable | `ECM_TRIAGE_API_KEY_ENV` | `--api-key-env` | `XAI_API_KEY` |
| Request shape | `ECM_TRIAGE_API_STYLE` | `--api-style` | `responses` |
| Structured output | `ECM_TRIAGE_STRUCTURED_OUTPUT` | `--structured-output` | `json_schema` |

`structured_output=json_schema` puts the JSON Schema in the request. If the
provider rejects it, the same call is retried with `json_object` and then with
no format field at all, and whatever comes back is validated against the same
schema locally. A provider that ignores schemas can still return a usable
answer; it cannot return one that breaks the contract. Set
`ECM_TRIAGE_STRUCTURED_OUTPUT` when you already know what the endpoint supports.

Demo mode needs no key and no network, and stays the default whenever the key
variable is empty.

## Command line

The same pipeline runs without the service, for batch jobs:

```bash
python -m ecm_triage samples/invoice_northwind_2026_0417.pdf --demo
python -m ecm_triage path/to/contract.pdf --output contract.json
```

It prints the JSON to stdout and exits with `2` for an unreadable document, `3` for a provider error and `4` for a response that failed validation.

## Configuration

`config/document_classes.json` holds the class list, the suggested departments and the defaults. Classes are data, not code. Abridged here; the shipped file lists ten classes:

```json
{
  "category_name": "ECM Document Triage",
  "min_confidence": 0.6,
  "max_input_chars": 120000,
  "departments": ["Finance", "Human Resources", "IT", "Procurement", "Legal", "Operations", "Sales", "Facilities"],
  "document_classes": [
    {"id": "Invoice", "description": "A bill requesting payment..."},
    {"id": "Policy", "description": "An internal policy, standard or procedure..."},
    {"id": "Other", "description": "Fallback for documents that do not fit any class above."}
  ]
}
```

The last class in the list is the fallback the prompt points at. Editing the file changes both the JSON Schema sent to the model and the validation applied to its reply.

| Variable | Default | Meaning |
| --- | --- | --- |
| `XAI_API_KEY` | unset | the key for the default provider, xAI |
| `ECM_TRIAGE_MODEL` | `grok-4.7` | model name (`XAI_MODEL` still works) |
| `ECM_TRIAGE_BASE_URL` | `https://api.x.ai/v1` | provider base URL (`XAI_BASE_URL` still works) |
| `ECM_TRIAGE_API_KEY_ENV` | `XAI_API_KEY` | name of the variable that holds the key |
| `ECM_TRIAGE_API_STYLE` | `responses` | `responses` or `chat_completions` |
| `ECM_TRIAGE_STRUCTURED_OUTPUT` | `json_schema` | `json_schema`, `json_object` or `none` |
| `ECM_TRIAGE_MODE` | `auto` | `auto`, `demo` or `live`; `auto` is live when the key is present |
| `ECM_TRIAGE_DB` | `data/triage.db` | SQLite file for history and the review queue |
| `ECM_TRIAGE_CONFIG` | `config/document_classes.json` | class configuration |

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | mode, model, threshold, class list, queue counts |
| `POST` | `/api/documents` | multipart upload of one or more files, returns `202` and queued records |
| `POST` | `/api/demo/samples` | process the three bundled sample documents |
| `GET` | `/api/documents?status=review&limit=50` | processing history, newest first |
| `GET` | `/api/documents/{id}` | one document with result, metadata, warnings and review decision |
| `POST` | `/api/documents/{id}/decision` | `{"action": "accept"}` or `{"action": "correct", "document_class": "Contract", "note": "..."}` |

A document moves `queued` -> `processing` -> `classified` or `review`, then to `accepted` or `corrected` after a decision, or to `failed` with the reason. Only documents in `review` can be decided; anything else returns `409`.

## Example: input and real output

Input: `samples/facilities_visit_notes.txt`, an undated set of notes from a walk-through with a contractor.

```text
Second floor walk-through - notes

walked the second floor with the contractor thursday morning, mostly the
east corridor. the AC units above the ceiling grid are the old split type,
two of them are dripping onto the tiles. contractor says the drain lines are
probably blocked and wants to come back with a ladder and a second person.
...
```

Real output of `python -m ecm_triage samples/facilities_visit_notes.txt`, run on
2026-12-11 against **Google's Gemini API** (provider: Google AI Studio, model
`gemini-3.5-flash-lite`, through its OpenAI-compatible endpoint). Nothing in the
block is edited:

```json
{
  "schema_version": 1,
  "mode": "live",
  "model": "gemini-3.5-flash-lite",
  "source": {
    "filename": "facilities_visit_notes.txt",
    "format": "txt",
    "pages": null,
    "characters": 660,
    "sha256": "db1b9feba03a69dba3a2498a60461af1db04522f84b62a045a2e6717f26e444a",
    "truncated": false
  },
  "warnings": [],
  "result": {
    "document_class": "Other",
    "confidence": 0.85,
    "title": "Second Floor Walk-Through Notes",
    "author": null,
    "document_date": null,
    "department": "Facilities",
    "retention_hint": "unknown",
    "summary": "Informal notes from a second-floor facilities walk-through detailing dripping AC units, broken lights, and an expired fire extinguisher. The author plans to follow up the following week.",
    "keywords": [
      "facilities",
      "walk-through",
      "maintenance",
      "AC units",
      "repairs"
    ],
    "rationale": "Informal site visit notes that do not fit standard business document classes.",
    "needs_review": false
  },
  "suggested_metadata": {
    "category": "ECM Document Triage",
    "attributes": [
      {
        "name": "DocumentClass",
        "type": "Text",
        "value": "Other"
      },
      {
        "name": "DocumentTitle",
        "type": "Text",
        "value": "Second Floor Walk-Through Notes"
      },
      {
        "name": "DocumentDate",
        "type": "Date",
        "value": null
      },
      {
        "name": "Author",
        "type": "Text",
        "value": null
      },
      {
        "name": "Department",
        "type": "Text",
        "value": "Facilities"
      },
      {
        "name": "RetentionHint",
        "type": "Text",
        "value": "unknown"
      },
      {
        "name": "ClassificationConfidence",
        "type": "Real",
        "value": 0.85
      },
      {
        "name": "Keywords",
        "type": "Text",
        "value": "facilities; walk-through; maintenance; AC units; repairs"
      },
      {
        "name": "Summary",
        "type": "Text",
        "value": "Informal notes from a second-floor facilities walk-through detailing dripping AC units, broken lights, and an expired fire extinguisher. The author plans to follow up the following week."
      },
      {
        "name": "NeedsReview",
        "type": "Text",
        "value": "No"
      }
    ]
  }
}
```

Two things are worth reading there. The Content Server payload is built only
from fields that passed validation, and `confidence` is the model's own number,
not a measured probability. The same document replayed in demo mode scores 0.38
and is routed to `review`: the number is model-specific, which is why the
threshold is a routing rule a records manager tunes rather than a calibrated
probability.

The invoice sample comes back `classified` in both modes, with a date, an
author, a vendor, a PO reference and a total.

xAI Grok remains the documented default, but it was not called live for this
repository. The run above is the only live call recorded here, and it used
Gemini.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

46 tests cover extraction for each format, schema validation (unknown class, bad confidence, bad date, unexpected fields), the Content Server mapping, review routing above and below the threshold, the review decision path through the store, the HTTP API end to end with `TestClient` (upload, batch run, accept, correct, conflict and failure paths), the CLI in demo mode, the prompt carrying the configured threshold, and the provider layer (configuration from the environment, both request shapes, the fallback when a provider rejects a JSON schema, and the key-variable error). The GitHub Actions workflow runs the same suite on Python 3.10 and 3.12, then builds the Docker image, starts the compose stack, and drives the health endpoint plus a batch run and an upload through the running container.

## Limitations

- **No OCR.** Scanned PDFs and image-only documents are rejected. A scanned page has no text layer, and pretending otherwise would produce confident nonsense. Add Tesseract or an OCR service before extraction if you need them.
- **Prompt injection is a real risk.** Document text is untrusted input. The system prompt says to treat it as data and the reply is constrained by a JSON schema, which limits the damage to bad metadata, but a document that argues for a class or a date can still influence the result. There is no guarantee here, only mitigation. Do not wire the output to a destructive action without review.
- **Confidence is not calibrated.** The number is the model's own estimate, not a measured probability. The threshold is a routing rule. Tune it against your own documents before trusting it.
- **Cost scales with pages.** At the prices listed on the xAI models page at the time of writing (2 USD per million input tokens, 6 USD per million output tokens for `grok-4.7`), a text page of roughly 500 to 800 tokens costs a fraction of a cent, but a large backlog adds up. Documents are truncated at `max_input_chars` (120,000 by default) and the truncation is reported as a warning.
- **Text only, English-tuned.** Extraction and prompt are oriented to Latin-script business documents. Arabic and mixed-language documents have not been tested.
- **One provider was exercised live.** The example above was produced with Google's Gemini API through its OpenAI-compatible endpoint. xAI Grok is the documented default and the request shape follows the current xAI docs, but no live Grok call was made for this repository, and the fallback path for providers without schema support was exercised only against a stub.
- **Provider behaviour varies.** The schema is a request, not a guarantee: a provider that ignores it is validated locally, so a loose model shows up as a validation error rather than bad metadata, but the fallback path is not exercised against real providers here.
- **Privacy.** In live mode the extracted text leaves your network and goes to the configured provider. Do not point this at a corpus that is not allowed to leave.
- **No Content Server connector.** The output is a category payload for your import tooling, not a call into Content Server.
- **Retention hints are suggestions.** They reflect what the document says, not your retention schedule. A records manager still owns the decision.
- **Single process.** SQLite and in-process background tasks are fine for one instance. A queue and a real database are the next step for anything bigger.
- **No authentication on the UI.** Run it on a trusted network or put it behind your own auth proxy.

## Repository layout

```
ecm_triage/
  api.py          FastAPI app: upload, history, review decisions, static UI
  service.py      extract -> classify -> validate -> map -> route
  extract.py      PDF, DOCX and text extraction
  provider.py     OpenAI-compatible client (xAI default) with retries and fallbacks
  schema.py       JSON Schema for the model plus independent validation
  mapping.py      Content Server category payload
  store.py        SQLite document store and review queue
  cli.py          command-line entry point
  static/         single-page UI (no build step)
config/document_classes.json
samples/          three synthetic sample documents and their recorded responses
tests/            pytest suite
```

The sample documents are synthetic and use invented companies. The recorded responses in `samples/fixtures/` were written for this repository so that demo mode runs offline; they are not live API output.

## License

MIT, see [LICENSE](LICENSE).
