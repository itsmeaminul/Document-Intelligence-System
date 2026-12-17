<img src="docs/logo.svg" alt="logo" width="64" align="left" />

# AI-Powered Document Intelligence System

Upload invoices, receipts, scans and spreadsheets; the system extracts structured invoice data, validates it,
flags what needs a human, and makes everything searchable
(keyword, semantic, and Bangla/English) through a REST API and a web UI.

## Architecture

```mermaid
flowchart LR
  U[Browser<br/>Next.js UI] -->|/api/proxy, adds API key server-side| P[Next.js server]
  P --> A[FastAPI]
  A -->|store file, enqueue| R[(Redis)]
  A <--> D[(PostgreSQL + pgvector)]
  R --> W[Celery workers]
  W --> T{File type<br/>magic bytes}
  T -->|PDF| P1[Text layer, OCR fallback per page]
  T -->|JPG PNG TIFF| P2[Preprocess + Tesseract]
  T -->|XLSX XLS CSV| P3[pandas / openpyxl / xlrd]
  P1 & P2 & P3 --> X[Rules extractor]
  X -->|gaps only| L[LLM: Gemini / OpenAI-compatible / Claude / Ollama]
  L -->|grounding check| X
  X --> V[Validation]
  V --> E[BGE-M3 ONNX embeddings]
  E --> D
  W --> D
```

**Pipeline stages** (each recorded in `processing_events` with duration and outcome):
`extract_text` → `index_text` (embeddings) → `extract_fields` → `validate`.

### Design decisions

| Decision                                                                       | Why                                                                                                                                                                                                     |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Python / FastAPI** instead of NestJS                                   | OCR, pandas and the LLM client are Python; one language, no bridge.                                                                                                                                     |
| **Hybrid extraction**: rules first, LLM only for missing/doubtful fields | Fast and free for the bulk; LLM cost and rate limits stay small. Measured: rules-only 91.5 % → hybrid 99.2 % on text documents.                                                                        |
| **Grounding check** on every LLM value                                   | A value must literally occur in the source text, otherwise it is discarded: "do not invent values".                                                                                                     |
| **Everything optional / `null`**                                       | Missing or uncertain data stays `null` and goes to review.                                                                                                                                            |
| **Validation decides review**, not model confidence alone                | Arithmetic (line × qty, Σ lines = subtotal, subtotal + tax = total), required fields, dates, currency, duplicates, low confidence, LLM outage.                                                        |
| **Celery + Redis**                                                       | OCR and LLM calls are slow; `acks_late`, retries, hard time limit. LLM outages are retried later, then flagged.                                                                                       |
| **PostgreSQL + pgvector**                                                | One store for metadata, JSONB results, full-text (`tsvector`) and vectors (HNSW).                                                                                                                     |
| **BGE-M3 via ONNX Runtime**                                              | Multilingual (Bangla works: P@10 0.94 vs 0.32 for MiniLM); no PyTorch at runtime; 1.7× faster than PyTorch with identical vectors. Runs locally, so document text never leaves the machine for search. |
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

| Method | Path                                                                                          | Purpose                                                                                                 |
| ------ | --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| POST   | `/documents`                                                                                | Upload one or many files (multipart `files`). Per-file result; content-type validated by magic bytes. |
| GET    | `/documents?status=&q=&sort=&order=&limit=&offset=` | List with status filter, search (file / supplier / invoice no.), sort (uploaded, name, pages, total), pagination. Each row carries supplier, invoice no., total, invoice count and open issues. |
| GET    | `/documents/stats` | Counts per status, invoices extracted and open errors in one query. |
| GET    | `/documents/{id}/status`                                                                    | Status + stage events (progress, durations, errors).                                                    |
| GET    | `/documents/{id}/result`                                                                    | Extracted invoices, confidences/sources, validation issues.                                             |
| GET    | `/documents/{id}/pages?q=`                                                                  | Per-page metadata (method, OCR confidence, chars) and in-document search match counts.                  |
| GET    | `/documents/{id}/pages/{n}`                                                                 | Text of one page.                                                                                       |
| GET    | `/documents/{id}/pages/{n}/image`                                                           | Original page rendered as PNG (PDF/image only).                                                         |
| GET    | `/documents/{id}/text`                                                                      | All extracted text as a plain-text download.                                                            |
| PATCH  | `/documents/{id}/extractions/{eid}`                                                         | Manual correction (audited in `corrections`), re-validates.                                           |
| POST   | `/documents/{id}/reprocess`                                                                 | Re-run a document.                                                                                      |
| POST   | `/documents/reprocess-failed`                                                               | Re-queue all failed documents.                                                                          |
| POST   | `/documents/reprocess-batch` | Re-queue selected documents (`{"ids": [...]}`, max 200); ones already running are skipped. |
| GET / PUT / DELETE | `/settings/llm`                                                                      | Read, override or reset the LLM provider / model / base URL / API key (key is write-only).                |
| POST   | `/settings/llm/test`                                                                          | One tiny extraction with the active LLM settings; reports ok/latency/error.                              |
| GET    | `/search?q=&mode=keyword\|semantic\|hybrid&supplier=&currency=&min_total=&max_total=&status=` | Search.                                                                                                 |
| GET    | `/health`                                                                                   | Liveness.                                                                                               |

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

## Tests

```bash
cd backend
pip install -r requirements.txt pytest
python -m pytest tests -q                                   # unit tests (OCR tests need Tesseract)
API_URL=http://localhost:8000 API_KEY=... python -m pytest tests -q   # + API integration tests
```

52 unit tests pass locally; OCR tests (4) additionally need Tesseract (they pass inside the Docker image), and
7 integration tests need a running stack. The suite covers: PDF text layer, OCR fallback, image OCR (PNG/JPG/TIFF),
XLSX/XLS/CSV incl. multi-sheet, corrupt/empty/spoofed files, number/date normalisation, rules extraction,
every validation rule, LLM hallucination discard, LLM failure degradation, per-document LLM
budget, and the API (auth, upload, processing, rejection, corrections, reprocess, search modes).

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

**Documents page.** A "needs your review" banner with *Review now* (opens the oldest flagged document), a status donut
plus clickable tiles, search (file / supplier / invoice no.), sortable columns, 25-per-page paging, per-row supplier,
invoice number and total, issue chips with the reason (hover for detail), a four-step progress indicator while a
document is processing, multi-select with *Reprocess selected*, and drag-and-drop anywhere on the page.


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
│   │   ├── main.py                  REST API (upload, status, results, search, corrections, reprocess, pages)
│   │   ├── tasks.py                 background job (Celery)
│   │   ├── worker.py                worker entrypoint
│   │   ├── validation.py            validation rules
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
│   │   ├── search/page.tsx          keyword + semantic search
│   │   ├── settings/page.tsx        LLM provider settings
│   │   ├── api/proxy/[...path]/     server-side proxy (adds API key)
│   │   └── layout.tsx · globals.css · icon.svg
│   ├── components/                  Nav, Logo, Uploader, PageViewer, PreviewModal, FileIcon
│   ├── lib/                         api.ts, format.ts
│   └── Dockerfile
│
├── scripts/                         dataset, evaluation, benchmarks
│   ├── generate_dataset.py  evaluate.py  large_run.py  make_large_pdf.py
│   └── embedding_benchmark.py  embedding_parity.py  quantize_bge.py
│
├── docs/                            EVALUATION.md, AI_DISCLOSURE.md, WALKTHROUGH.md,
│                                    logo.svg, raw result JSON
├── docker-compose.yml               db · redis · api · worker · frontend
├── .env.example
└── README.md · PLAN.md
```
