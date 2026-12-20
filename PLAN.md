'0251

# Plan: AI-Powered Document Intelligence System (3 days)

Source: "Ai Engineer Task 1.3.pdf". Full scope is kept; the deadline is 3 days.

## Requirements (from the brief)

- Task 1: ingest PDF, JPG, PNG, TIFF, XLSX, XLS, CSV. OCR for scans and images, spreadsheet parsing, multi-page PDFs (~1000 pages), multi-sheet files, poor image quality, corrupt files.
- Task 2: extract invoice number, date, supplier, customer, subtotal, tax, total, currency, line items as JSON. Never invent values (use null).
- Task 3: validation (missing fields, wrong numbers, duplicates, subtotal/tax/line-item/total consistency), flag for manual review. Also PDF-PDF and PDF-Excel cross-verification (from the scenario).
- Task 4: REST API: upload, status, results, search, manual corrections, reprocess failed jobs. Background processing.
- Task 5: database (metadata, text, structured results, validation errors, processing history), keyword filter + semantic search.
- Task 6: React/Next.js UI: multi-upload, progress, inspect, validation errors, correct values, search.
- Task 7: automated tests; evaluation on a labelled dataset (accuracy, processing time, success rate, failure rate).
- Non-functional: speed, scalability, reliability, security.

## Stack

| Layer        | Choice                                                                                                                                                                                                                                                                                           |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| API          | FastAPI (Python)                                                                                                                                                                                                                                                                                 |
| Queue        | Redis + Celery                                                                                                                                                                                                                                                                                   |
| DB           | PostgreSQL + pgvector                                                                                                                                                                                                                                                                            |
| OCR          | PyMuPDF (text layer first), Tesseract + OpenCV preprocessing for scans/images                                                                                                                                                                                                                    |
| Spreadsheets | pandas, openpyxl, xlrd                                                                                                                                                                                                                                                                           |
| Extraction   | Hybrid, no paid key needed: (1) rule/regex extractor (fast, deterministic), (2) local LLM via Ollama (e.g. qwen2.5 3B/7B, JSON-schema output) for missing/low-confidence fields. LLM is behind a provider interface, so Gemini/Groq/Claude can be plugged in with a key later. Null when unsure. |
| Embeddings   | sentence-transformers (local)                                                                                                                                                                                                                                                                    |
| Frontend     | Next.js + Tailwind                                                                                                                                                                                                                                                                               |
| Infra        | Docker Compose                                                                                                                                                                                                                                                                                   |

## Pipeline

Upload -> validate type/size/magic bytes -> store -> queue -> worker:
detect type/corruption -> extract text (PDF/image/spreadsheet) -> LLM extraction -> validation + cross-checks -> embed + index -> save with status history.

## Database tables

documents, document_text (page, text, ocr_confidence, method, embedding), extractions (JSONB, confidences), line_items, validation_issues, corrections, processing_events.

## Validation rules

Required fields; numeric parse; ISO currency; sum(line items)=subtotal; subtotal+tax=total; qty*unit_price=amount (tolerance); date plausible; duplicates (sha256 + supplier/number/total); cross-verification by invoice number between PDFs and Excel; low confidence or any failure -> needs_review.

## Schedule

| Day | Work                                                                                                                   | Exit criteria                    |
| --- | ---------------------------------------------------------------------------------------------------------------------- | -------------------------------- |
| 1   | Repo, Docker Compose, DB schema, PDF/image/Excel/CSV pipelines, corrupt-file handling, synthetic dataset generator     | Every file type yields text/rows |
| 2   | Claude extraction, validation engine, REST endpoints, Celery jobs, embeddings, search, API tests                       | End-to-end via API               |
| 3   | Next.js UI, remaining tests, evaluation (incl. ~1000-page run), README, architecture diagram, AI-use disclosure, video | Submission ready                 |

Reserve the last 3-4 hours of Day 3 for evaluation, docs and video; no new features then.

## Deliverables checklist

- [ ] Git repo with source
- [ ] README + setup
- [ ] Architecture diagram + DB schema
- [ ] Working API + frontend
- [ ] PDF / image / Excel / CSV pipelines
- [ ] Automated tests + results
- [ ] Evaluation report (measured metrics only)
- [ ] Recorded walkthrough
- [ ] AI prompts + AI-assisted development disclosure

## Risks

- Day 2 is the heaviest; cut UI polish first if behind.
- Scan OCR quality limits accuracy; budget for preprocessing.
- 1000-page LLM cost/latency: split into invoices, send only relevant pages.
- Only report numbers actually measured.

## Assumptions (change if wrong)

FastAPI instead of NestJS; NO Claude key available -> hybrid rules + local Ollama LLM (CPU only, 30 GB RAM, no GPU); local Tesseract; synthetic labelled dataset unless real samples are provided.

## Progress log

- Day 1: repo scaffold, Docker Compose, DB schema, PDF/image/spreadsheet pipelines, dataset generator and pipeline tests done.
  OCR preprocessing was tuned from measurements: the first version (minAreaRect deskew + adaptive threshold) lost the leading characters of lines even on clean images; Otsu + projection-profile deskew fixed it.
- Decision update: user will try free Gemini (Google AI Studio key, GEMINI_API_KEY in .env) as the primary LLM provider; rules extractor + local Ollama remain as fallback when rate-limited/offline. Free-tier limits and data-use terms must be checked in AI Studio; use only synthetic data with it.
- Decision (Day 1): no Claude API key, so extraction is hybrid rules + local Ollama, provider-pluggable. Accuracy of each stage will be measured separately in the evaluation.
- Day 2 done: hybrid extraction (rules + Gemini), validation, cross-verification, REST API, Celery, embeddings, keyword/semantic/hybrid search. 53 tests pass (4 OCR tests need Tesseract, they pass in the container).
  Measured fixes: digital-PDF lines rebuilt from word boxes; embedding after fork took 45-65 s -> per-process load, <1 s; gemini-2.5-flash is retired for new keys (404) -> gemini-3.5-flash-lite with thinkingLevel=low, ~1-2 s per call (default thinking on 3.5-flash took 25-90 s under load).
  Known: duplicate flag lands on whichever of two concurrent uploads commits second; Excel+CSV copies of the same invoices count as duplicates by design.
- Embedding model switched to BAAI/bge-m3 via ONNX Runtime (no PyTorch): measured on 300 synthetic invoices, MiniLM vs BGE-M3 -> English P@10 0.98 vs 0.99, Bangla P@10 0.32 (random 0.31) vs 0.94, supplier hit@1 0.575 vs 0.95, 19 vs 731 ms/doc (torch). ONNX matched torch exactly (cosine 1.00000) and was 1.7x faster (307 vs 522 ms/text, 32 texts, 4 threads). Live check through the API on 40 mixed/degraded docs: English P@10 0.83 / MRR 1.00, Bangla P@10 0.79 / MRR 1.00 (random ~0.30). Image is 5.3 GB (model baked in); worker concurrency 2 to fit RAM.
- Validation caught OCR digit errors on degraded scans (e.g. '670.00' read for '5670.00'): 4 of 40 docs went to needs_review, correctly.
- Day 3 done so far: Next.js UI (staged upload with previews and short error badges, status tiles, review/correct, search); final evaluation on fresh data (text docs 99.2 % hybrid vs 87.9 % rules-only, 100 % doc success, 3 silent errors of 160); 1000-page run 1198 s (embeddings 77 %), 1000/1000 invoices; docs written (README, EVALUATION, AI_DISCLOSURE, WALKTHROUGH).
- Next (user request): work on accuracy (OCR-name errors, poor scans) and Docker image size (5.3 GB; int8 quantised BGE-M3, multi-stage build, drop unused deps), plus faster embeddings for large PDFs.
- (old) Day 3 TODO: Next.js UI, evaluation (needs varied-layout dataset + 1000-page run), README, architecture diagram, AI-use disclosure, video.
- Day 1 remaining: none blocking. Next: Day 2 (extraction, validation, API, Celery, search).
- Done: int8 BGE-M3 (image 5.34 -> 2.61 GB, 1000 pages 1198 -> 310 s, accuracy unchanged), page-by-page viewer (prev/next/jump/search/original image), light/dark/system theme toggle.
- Removed the cross-verification feature (UI, `/verify`, tests, evaluation): it is mentioned only in the assignment's Scenario text, not in any Task 1-7 or Deliverable. Task 3 (within-document consistency) is unaffected.
- Done: pluggable LLM providers (Gemini, OpenAI-compatible, Anthropic, Ollama, rules) + Settings page overriding the .env default (encrypted key, per-document pickup, test button). Pinned tokenizers<1.0 (1.0 removed enable_truncation and broke a fresh image build).
- Done: Documents page redesign (review banner, status donut, search/sort/paging, invoice summary per row, stage stepper, bulk retry, page-wide drop) + `/documents/stats`, `/documents/reprocess-batch`, search/sort on `/documents`.
- Done: review page redesign (original page beside the form, issues under their field, Approve / Approve all / Next to review, approval audit trail in extractions.approved_* and validation_issues.resolved_*, startup migration for existing databases).
- Done: search upgrade (word-start + trigram typo matching, semantic relevance floor measured on 26 queries, identifiers looked up exactly, results enriched) and a new Search page (search as you type, highlights, how-it-matched badges, filters).
- Cross-verification restored (user decision, 2026-12-20): `/verify` + Cross-verify page, now with number normalisation, supplier/duplicate warnings, links to documents and CSV export. The removal commit had also deleted 13 unrelated LLM/review tests; they are back.
- Cross-verification made smarter (2026-12-20): *Check everything* mode (`GET /verify/auto`, no picking), possible-match pairing for OCR slips (one character off + same total; sequential numbers alone never pair, found in a live run), *number reused* status for unrelated invoices sharing a number, re-uploads counted once, plain-language results page. Demo set `test-data/11-cross-verification/`.
