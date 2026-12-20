<img src="docs/logo.svg" alt="logo" width="64" align="left" />

# AI-Powered Document Intelligence System

Upload invoices, receipts, scans and spreadsheets; the system extracts structured invoice data, validates it,
flags what needs a human, cross-checks documents against each other (PDF vs PDF, PDF vs Excel/CSV), and makes everything searchable
(keyword, semantic, and Bangla/English) through a REST API and a web UI.

## Walkthrough

▶ **[Watch the recorded walkthrough of the working application](docs/application-walkthrough.mp4)** (30 min, MP4, 42 MB)

It covers uploading a mixed batch, processing progress, extracted data and validation, manual review and
corrections, search, cross-verification, the API, tests and evaluation.

## Architecture

### 1. System overview

```mermaid
flowchart TB
  user(["👤 User in the browser"]) --> UI
  client(["🔌 Other programs · X-API-Key"]) --> API

  subgraph FE["Frontend · Next.js · port 3000"]
    UI["Web UI<br/>Documents · Review · Search<br/>Cross-verify · Settings"] --> PX["Server proxy<br/>adds the API key"]
  end

  subgraph BE["Backend · FastAPI · port 8000"]
    API["REST API<br/>upload · status · results · review<br/>search · cross-verification · settings"]
  end

  subgraph BG["Background processing"]
    R[("Redis<br/>job queue")] -->|"② take the job"| W["Celery worker<br/>text → fields → checks"]
  end

  subgraph ST["Storage"]
    DB[("PostgreSQL 16 + pgvector<br/>results · page text · embeddings · audit<br/>+ uploads volume for the original files")]
  end

  PX --> API
  API -->|"① save the file, queue a job"| R
  W -->|"③ save results and vectors"| DB
  W -.->|"only fields the rules missed"| LLM["LLM, optional<br/>Gemini · OpenAI-compatible<br/>Claude · Ollama"]
  API <-->|"read · search · correct"| DB

  style FE fill:#eef2ff,stroke:#4f46e5,stroke-width:2px,color:#3730a3
  style BE fill:#ecfdf5,stroke:#059669,stroke-width:2px,color:#065f46
  style BG fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
  style ST fill:#f0f9ff,stroke:#0284c7,stroke-width:2px,color:#075985
```

### 2. Processing one document (inside the worker)

```mermaid
flowchart TB
  IN(["Uploaded file"]) --> T{"File type<br/>by magic bytes"}
  T -->|"PDF"| P1["Text layer<br/>OCR fallback per page"]
  T -->|"JPG · PNG · TIFF"| P2["Clean up the image<br/>then Tesseract OCR"]
  T -->|"XLSX · XLS · CSV"| P3["Read the rows<br/>pandas · openpyxl · xlrd"]
  P1 & P2 & P3 --> S1["① extract_text<br/>text of every page"]
  S1 --> S2["② index_text<br/>BGE-M3 embeddings, ONNX int8, local"]
  S2 --> S3["③ extract_fields<br/>rules first"]
  S3 -->|"only the gaps"| L["LLM"]
  L -->|"grounding check:<br/>the value must be in the text"| S3
  S3 --> S4["④ validate<br/>arithmetic · required fields · dates<br/>currency · duplicates · confidence"]
  S4 -->|"all checks pass"| OK(["completed"])
  S4 -->|"error or doubt"| RV(["needs_review<br/>a person checks it on the Review page"])
```

Each stage is recorded in `processing_events` with its duration and outcome. Search and cross-verification
are not part of this pipeline: they run on demand over the stored results.

### Design decisions

| Decision                                                                       | Why                                                                                                                                                                                                                                                                                                                                               |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Python / FastAPI** instead of NestJS                                   | OCR, pandas and the LLM client are Python; one language, no bridge.                                                                                                                                                                                                                                                                               |
| **Hybrid extraction**: rules first, LLM only for missing/doubtful fields | Fast and free for the bulk; LLM cost and rate limits stay small. Measured: rules-only 91.5 % → hybrid 99.2 % on text documents.                                                                                                                                                                                                                  |
| **Grounding check** on every LLM value                                   | A value must literally occur in the source text, otherwise it is discarded: "do not invent values".                                                                                                                                                                                                                                               |
| **Everything optional / `null`**                                       | Missing or uncertain data stays `null` and goes to review.                                                                                                                                                                                                                                                                                      |
| **Validation decides review**, not model confidence alone                | Arithmetic (line × qty, Σ lines = subtotal, subtotal + tax = total), required fields, dates, currency, duplicates, low confidence, LLM outage.                                                                                                                                                                                                  |
| **Celery + Redis**                                                       | OCR and LLM calls are slow; `acks_late`, retries, hard time limit. LLM outages are retried later, then flagged.                                                                                                                                                                                                                                 |
| **PostgreSQL + pgvector**                                                | One store for metadata, JSONB results, full-text (`tsvector`) and vectors (HNSW).                                                                                                                                                                                                                                                               |
| **BGE-M3 via ONNX Runtime**                                              | Multilingual (Bangla works: P@10 0.94 vs 0.32 for MiniLM); no PyTorch at runtime; 1.7× faster than PyTorch with identical vectors. Runs locally, so document text never leaves the machine for search.                                                                                                                                           |
| **LLM is the only external call, and it is pluggable**                   | Used only for fields the rules missed. Providers: Gemini (default, free tier), any OpenAI-compatible endpoint (OpenAI, Groq, OpenRouter, LM Studio, vLLM), Anthropic Claude, Ollama (local), or rules-only. Rate limits are handled (retry, per-document budget, flag for review). Defaults come from `.env`; the Settings page overrides them. |

## Quick start

Requirements: Docker with Compose. (Node 18+ and Python 3.12 only if you develop outside Docker.)

```bash
cp .env.example .env          # set API_KEY; optionally GEMINI_API_KEY (free key from Google AI Studio)
docker compose up -d --build  # first build downloads BGE-M3 and quantises it to int8 (569 MB) inside the image; images are ~2.6 GB each
```

| Service            | URL                                                    |
| ------------------ | ------------------------------------------------------ |
| Web UI             | http://localhost:3000                                  |
| API + OpenAPI docs | http://localhost:8000/docs (send header `X-API-Key`) |

Without `GEMINI_API_KEY` the system runs rules-only (everything still works; fields the rules cannot find are
left empty and flagged).

Generate a labelled sample set and try it:

```bash
pip install faker reportlab pymupdf opencv-python-headless pandas openpyxl xlwt pillow
python scripts/generate_dataset.py --out data/sample --count 20 --seed 1
# then drag data/sample/* into http://localhost:3000
```

## REST API

All routes need `X-API-Key` except `GET /health`.

| Method             | Path                                          | Purpose                                                                                                                                                                                                                                                                                                                                                                          |
| ------------------ | --------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| POST               | `/documents`                                | Upload one or many files (multipart `files`). Per-file result; content-type validated by magic bytes.                                                                                                                                                                                                                                                                          |
| GET                | `/documents`                                | List documents. Query: `status`, `q` (file / supplier / invoice no.), `sort` (uploaded, name, pages, total), `order`, `limit`, `offset`. Each row has supplier, invoice no., total, invoice count and open issues.                                                                                                                                                   |
| GET                | `/documents/stats`                          | Counts per status, invoices extracted and open errors in one query.                                                                                                                                                                                                                                                                                                              |
| GET                | `/documents/{id}/status`                    | Status + stage events (progress, durations, errors).                                                                                                                                                                                                                                                                                                                             |
| GET                | `/documents/{id}/result`                    | Extracted invoices, confidences/sources, validation issues.                                                                                                                                                                                                                                                                                                                      |
| GET                | `/documents/{id}/pages`                     | Per-page metadata (method, OCR confidence, chars). `?q=` adds in-document match counts.                                                                                                                                                                                                                                                                                        |
| GET                | `/documents/{id}/pages/{n}`                 | Text of one page.                                                                                                                                                                                                                                                                                                                                                                |
| GET                | `/documents/{id}/pages/{n}/image`           | Original page rendered as PNG (PDF/image only).                                                                                                                                                                                                                                                                                                                                  |
| GET                | `/documents/{id}/text`                      | All extracted text as a plain-text download.                                                                                                                                                                                                                                                                                                                                     |
| PATCH              | `/documents/{id}/extractions/{eid}`         | Manual correction (audited in `corrections`), re-validates.                                                                                                                                                                                                                                                                                                                    |
| POST               | `/documents/{id}/extractions/{eid}/approve` | Reviewer confirms one flagged invoice as it is: its open issues are kept but marked resolved (who/when recorded).                                                                                                                                                                                                                                                                |
| POST               | `/documents/{id}/approve`                   | Approve every flagged invoice in the document and settle its document-level notes; the document becomes `completed`.                                                                                                                                                                                                                                                           |
| POST               | `/documents/{id}/reprocess`                 | Re-run a document.                                                                                                                                                                                                                                                                                                                                                               |
| POST               | `/documents/reprocess-failed`               | Re-queue all failed documents.                                                                                                                                                                                                                                                                                                                                                   |
| POST               | `/documents/reprocess-batch`                | Re-queue selected documents (`{"ids": [...]}`, max 200); running ones are skipped.                                                                                                                                                                                                                                                                                             |
| DELETE             | `/documents/{id}`                           | Delete a document, its data and stored file (409 while it is being processed).                                                                                                                                                                                                                                                                                                   |
| POST               | `/documents/delete-batch`                   | Delete selected documents (`{"ids": [...]}`, max 200); running ones are skipped.                                                                                                                                                                                                                                                                                               |
| GET / PUT / DELETE | `/settings/llm`                             | Read, override or reset the LLM provider / model / base URL / API key (key is write-only).                                                                                                                                                                                                                                                                                       |
| POST               | `/settings/llm/test`                        | One tiny extraction with the active LLM settings; reports ok/latency/error.                                                                                                                                                                                                                                                                                                      |
| GET                | `/search`                                   | Search. Query: `q`, `mode` (`keyword`, `semantic`, `hybrid`), `supplier`, `currency`, `min_total`, `max_total`, `status`, `limit`. Keyword = whole words, then names, word starts and typo-tolerant names (trigram); semantic has a relevance floor; hybrid fuses both (RRF). Each result says how it matched and carries supplier, invoice no. and total. |
| POST               | `/verify`                                   | Cross-verify two document sets (PDF vs PDF, PDF vs Excel/CSV): `{"group_a": [ids], "group_b": [ids]}`, max 500 each. Matched by invoice number; reports match / mismatch / missing per invoice.                                                                                                                                                                                |
| GET                | `/verify/auto`                              | Check everything: every invoice number found in more than one different file is compared across those files (re-uploads of the identical file count once).                                                                                                                                                                                                                       |
| GET                | `/health`                                   | Liveness.                                                                                                                                                                                                                                                                                                                                                                        |

Extraction result shape (every field may be `null`):

```json
{"invoice_number":"INV-2025-00001","invoice_date":"2025-03-04","supplier_name":"Acme Ltd","customer_name":"Globex Corp",
 "subtotal":"25.50","tax":"2.55","total":"28.05","currency":"USD",
 "line_items":[{"description":"Widget","quantity":"2","unit_price":"10.00","amount":"20.00"}],
 "confidences":{"total":0.9},"sources":{"total":"rules"},"notes":[]}
```

## Database schema

Full DDL in [`backend/schema.sql`](backend/schema.sql).

```mermaid
erDiagram
  documents ||--o{ document_text : has
  documents ||--o{ extractions : has
  documents ||--o{ validation_issues : has
  documents ||--o{ processing_events : logs
  extractions ||--o{ line_items : has
  extractions ||--o{ corrections : audited_by
  extractions ||--o{ validation_issues : about
  documents {
    uuid id PK
    text filename
    char sha256
    text status
    int page_count
    text error
    int attempts
  }
  document_text {
    bigint id PK
    int page
    text text
    text method
    real ocr_confidence
    vector1024 embedding
    tsvector tsv
  }
  extractions {
    bigint id PK
    jsonb data
    jsonb confidences
    text invoice_number
    text supplier_name
    numeric total
    bool needs_review
  }
  line_items {
    bigint id PK
    text description
    numeric quantity
    numeric unit_price
    numeric amount
  }
  validation_issues {
    bigint id PK
    text rule
    text severity
    text field
    text message
  }
  corrections {
    bigint id PK
    text field
    text old_value
    text new_value
    text corrected_by
  }
  processing_events {
    bigint id PK
    text stage
    text status
    int duration_ms
    text detail
  }
```

## Validation rules

Missing required fields · unparsable/future/implausible dates · unknown ISO currency · negative amounts ·
`quantity × unit_price ≠ amount` · `Σ line amounts ≠ subtotal` · `subtotal + tax ≠ total` (tolerance 0.02) ·
implausible tax rate · duplicate invoice (same supplier + number) and duplicate file (sha256) · low confidence ·
missing line items · LLM unavailable. Errors and the review-trigger warnings set `needs_review`.

**Cross-verification** (page *Cross-verify*) checks that documents describing the same invoice agree: an invoice
PDF against another PDF, or against an Excel/CSV register.

- *Check everything* (`GET /verify/auto`, the default): no picking; every invoice number that appears in more than one
  different file is compared. Re-uploads of the identical file (same SHA-256) count once.
- *Choose documents* (`POST /verify`): side A against side B, e.g. all PDFs against the register (one-click preset).
  Also reports invoices that are only on one side.

Matching uses the invoice number with spaces, dashes and case ignored (`INV-001` = `inv 001`). Result per invoice:
**agrees**; **disagrees** (date, currency, subtotal, tax or total differ by more than 0.02); **possible match** (numbers
one character apart, as with an OCR slip, *and* the total agrees, or the same supplier + date + total under another
number: sequential numbers alone never pair); **number reused** (same number but another supplier and total: two
invoices, not a contradiction); **missing** on one side. Supplier spelling and line-item count are only noted.
Reviewer corrections are used. Demo set: `test-data/11-cross-verification/`.

## Tests

```bash
cd backend
pip install -r requirements-dev.txt                         # app deps + pytest, reportlab, faker, xlwt
python -m pytest tests -q                                   # unit tests (OCR tests need Tesseract)
API_URL=http://localhost:8000 API_KEY=... python -m pytest tests -q   # + API integration tests
```

138 tests: 124 unit tests and 14 integration tests that need a running stack.

**Latest run (20 Dec 2026): 133 passed, 5 skipped, 0 failed** on the host. The 4 OCR tests skip there because the host has
no Tesseract; they pass inside the worker image (14/14 pipeline tests). The fifth skip is a Settings test that skips itself
rather than overwrite a saved LLM setting. Full output, commands and coverage: [`docs/TEST_RESULTS.md`](docs/TEST_RESULTS.md).

The suite covers: PDF text layer, OCR fallback, image OCR (PNG/JPG/TIFF),
XLSX/XLS/CSV incl. multi-sheet, corrupt/empty/spoofed files, number/date normalisation, rules extraction,
every validation rule, cross-verification, LLM hallucination discard, LLM failure degradation, per-document LLM
budget, and the API (auth, upload, processing, rejection, corrections, approval, reprocess, delete, search modes,
LLM settings, cross-verification).

## Evaluation

See [`docs/EVALUATION.md`](docs/EVALUATION.md): 100 % document success on 65 valid files, 99.2 % field accuracy on
text documents (91.5 % rules-only), 1000-page PDF in ~5 min (310 s, int8 embeddings) with 1000/1000 invoices found. Synthetic data: read the
limitations section.

```bash
python scripts/generate_dataset.py --out data/eval --count 60 --seed 777
API_URL=http://localhost:8000 API_KEY=... python scripts/evaluate.py --dataset data/eval --out docs/evaluation
python scripts/make_large_pdf.py --out data/large --pages 1000 && python scripts/large_run.py data/large
```

## Security

* API key on every route (constant-time compare); the browser never sees it (Next.js server-side proxy).
* Uploads: size cap, content sniffed by magic bytes (extension spoofing rejected), server-chosen file names
  (no path traversal), decompression-bomb guard for images, containers run as a non-root user.
* Parameterised SQL everywhere; LLM output is schema-constrained and grounded before it is stored.
* Error messages returned to clients do not contain server paths.
* Secrets live in `.env` (git-ignored). The chosen LLM receives only the text of documents that need an LLM; use
  Ollama, a local OpenAI-compatible server, or rules-only for fully local processing.
* API keys typed in the Settings page are encrypted at rest (Fernet; key from `SETTINGS_SECRET`, else `API_KEY`), never
  returned by the API, never logged, dropped when the provider/URL changes, and the `.env` key is never sent to a URL
  typed in the UI. Cloud-metadata addresses are refused as base URLs; localhost/private hosts are allowed (local LLMs).
* **Not implemented:** per-client rate limiting, user accounts / per-user authorisation, virus scanning, TLS
  termination (put a reverse proxy in front for production).

## UI notes

**Cross-verify page.** Opens with *Check everything* already run: a one-line verdict in words ("7 of 9 agree ·
2 disagree"), a proportion bar, filters (Needs attention, Disagree, Possible match, Missing, Agree), and one card per
invoice with the reason in words ("Total 26,503.08 vs 26,508.08 (+5.00)") and links to both files; a card expands to a
side-by-side table of every field with ✓ / ✗. *Choose documents* adds two pickers (search by file, supplier or invoice
no.; PDF / Excel filter; *PDFs & images ⇄ Excel/CSV* preset; swap). Results download as CSV.

**Documents page.** A "needs your review" banner with *Review now* (opens the oldest flagged document), a status donut
plus clickable tiles, search (file / supplier / invoice no.), sortable columns, 25-per-page paging, per-row supplier and
invoice number, issue chips with the reason (hover for detail), a four-step progress indicator while a
document is processing, multi-select with *Reprocess selected*, and drag-and-drop anywhere on the page.

**Search page.** Results appear as you type (the query is kept in the URL, so a search can be shared). Three modes:
*Smart* (default), *Exact words* and *By meaning*. Matched words are highlighted, every result shows supplier, invoice
number, total and status, and a badge says how it matched (Exact, Name match, Word start, Similar spelling, Similar meaning).
Typos in names (`Zylkar` → Zylker) and word starts (`brak` → brake) are found; a nonsense query returns *no results*
instead of the closest-looking documents. Invoice numbers and amounts are looked up exactly, without similar-meaning noise.

**Review page.** The original page sits next to the form (sticky, with page navigation), so values can be checked without
scrolling. Each check message appears under the field or line item it is about, with a source/confidence badge per field.
*Approve invoice* / *Approve all* let a reviewer accept a flagged invoice as it is (for example a genuine duplicate);
editing a value withdraws the approval and re-validates. *Next to review →* jumps to the oldest flagged document.
The processing timeline is folded away at the bottom.

Settings page (`/settings`): pick the LLM provider (Gemini, OpenAI-compatible, Claude, Ollama, rules-only), model, base URL
and API key. A saved override wins over `.env`; "Reset to default" returns to `.env`. It applies to the next document
processed (the worker reads it per document, no restart). Local models running on the host: use
`http://host.docker.internal:11434` (Ollama) or `:1234/v1` (LM Studio).

Page-by-page text viewer (prev/next/jump, in-document search, original page image, keyboard arrows) and a
light / system / dark theme toggle in the navigation bar.

## Known limitations

See the limitations section of the evaluation report. In short: synthetic evaluation data; OCR single-character
errors in names are not detectable by arithmetic; BGE-M3 (int8, ONNX) embedding is still the largest stage (≈ 0.23 s/page on CPU; 1000 pages in 310 s end to end);
Gemini free-tier rate limits add latency (handled by retries/flags); only Gemini was tested against a real API: the OpenAI-compatible,
Claude and Ollama adapters are covered by mocked-HTTP tests only; UI was verified at the HTTP/type level, not
with automated browser tests.

## Repository layout

```
Document-Intelligence-System/
├── backend/                         Python · FastAPI + Celery
│   ├── app/
│   │   ├── main.py                  REST API (upload, status, results, search, corrections, reprocess, pages, verify)
│   │   ├── tasks.py                 background job (Celery)
│   │   ├── worker.py                worker entrypoint
│   │   ├── validation.py            validation rules + cross-verification
│   │   ├── embeddings.py            BGE-M3 (ONNX int8)
│   │   ├── config.py                .env settings
│   │   ├── db.py                    database connection
│   │   ├── llm_config.py            effective LLM config, key encryption, URL checks
│   │   ├── settings_api.py          /settings/llm endpoints
│   │   ├── pipelines/               file → text/rows
│   │   │   ├── detect.py            magic-byte file typing
│   │   │   ├── pdf.py               PDF text layer
│   │   │   ├── image.py             image cleanup (Otsu, deskew)
│   │   │   ├── ocr.py               Tesseract
│   │   │   ├── spreadsheet.py       XLSX/XLS/CSV
│   │   │   └── types.py
│   │   └── extraction/              text → structured invoice
│   │       ├── rules.py             rule-based extraction
│   │       ├── llm.py               Gemini / OpenAI-compatible / Anthropic / Ollama
│   │       ├── service.py           hybrid (rules first, LLM for the rest)
│   │       ├── normalize.py
│   │       └── schema.py
│   ├── tests/                       test_pipelines, test_extraction_validation,
│   │                                test_api_integration, test_llm_settings
│   ├── tools/                       quantize_bge_onnx.py, reembed.py
│   ├── schema.sql                   database schema
│   ├── Dockerfile
│   └── requirements*.txt
│
├── frontend/                        Next.js 14 · React · TypeScript
│   ├── app/
│   │   ├── page.tsx                 home / upload / list
│   │   ├── documents/[id]/page.tsx  document detail
│   │   ├── search/page.tsx          search as you type: exact, typo-tolerant and by meaning
│   │   ├── compare/page.tsx         cross-verification: check everything, or side A vs side B
│   │   ├── settings/page.tsx        LLM provider settings
│   │   ├── api/proxy/[...path]/     server-side proxy (adds API key)
│   │   └── layout.tsx · globals.css · icon.svg
│   ├── components/                  Nav, Footer, Logo, Uploader, PageViewer, OriginalPane, PreviewModal,
│   │                                FileIcon, Donut
│   ├── lib/                         api.ts, format.ts
│   └── Dockerfile
│
├── scripts/                         dataset, evaluation, benchmarks
│   ├── generate_dataset.py  evaluate.py  large_run.py  make_large_pdf.py
│   └── embedding_benchmark.py  embedding_parity.py  quantize_bge.py
│
├── docs/                            EVALUATION.md, TEST_RESULTS.md, AI_DISCLOSURE.md, assignment PDF,
│                                    logo.svg, raw result JSON, application-walkthrough.mp4
├── test-data/                       manual test sets 01-11 (formats, layouts, multi-page, image quality,
│                                    spreadsheets, validation, duplicates, should-fail, search, large files,
│                                    cross-verification), each with expected.json
├── docker-compose.yml               db · redis · api · worker · frontend
├── .env.example
└── README.md
```
