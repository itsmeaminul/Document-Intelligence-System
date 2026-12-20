# Test results

Run on **20 December 2026** against commit `0050f3a`, with the full Docker stack running.

| | Tests | Passed | Skipped | Failed |
|---|---:|---:|---:|---:|
| Full suite (host, against the running API) | 138 | **133** | 5 | 0 |
| Pipeline tests inside the worker image (with Tesseract) | 14 | **14** | 0 | 0 |

Between the two runs, every test passed except one, which skips on purpose (see below).

## 1. Full suite

```bash
cd backend
API_URL=http://localhost:8000 API_KEY=... python -m pytest tests -q -rs
```

Environment: Python 3.13.12 on Linux, no Tesseract on the host.

```
....s................................................................... [ 52%]
.....................................................ssss.........       [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/test_api_integration.py:84: an LLM override is saved on this system; use Settings > Reset first to run this test
SKIPPED [1] tests/test_pipelines.py:41: tesseract not installed
SKIPPED [3] tests/test_pipelines.py:51: tesseract not installed
133 passed, 5 skipped, 1 warning in 30.34s
```

The one warning is PyMuPDF's notice that the `fitz` import name is deprecated. It does not affect results.

### Why 5 tests were skipped

| Skipped | Reason | Covered elsewhere? |
|---|---|---|
| 4 OCR tests (scanned PDF, PNG, JPG, TIFF) | The host has no Tesseract installed. | Yes: they pass inside the worker image (section 2). |
| 1 Settings test (`test_llm_settings_override_never_exposes_key_and_resets`) | It changes and then resets the LLM setting. A setting was saved on this system, so the test skips itself rather than wipe it. | It runs on a system with no saved setting (Settings > Reset first). The same key-handling rules are also covered by 39 unit tests in `test_llm_settings.py`. |

## 2. Pipeline tests inside the worker image

The OCR tests need Tesseract, which is in the worker image. They were run in a throwaway copy of the worker
container, with the tests and scripts mounted and the dev requirements installed. The running stack was not touched.

```bash
docker compose run --rm --no-deps \
  -v "$PWD/backend/tests:/tmp/r/backend/tests:ro" \
  -v "$PWD/backend/pytest.ini:/tmp/r/backend/pytest.ini:ro" \
  -v "$PWD/scripts:/tmp/r/scripts:ro" \
  --entrypoint sh worker -c '
    pip install -q "pytest>=8.0" "reportlab>=4.2" "faker>=25.0" "xlwt>=1.3"
    cd /tmp/r/backend && PYTHONPATH=/app python -m pytest tests/test_pipelines.py -q'
```

Environment: Python 3.12.16, Tesseract 5.5.0.

```
14 passed, 1 warning in 13.31s
```

## 3. What the tests cover

| File | Tests | What it checks |
|---|---:|---|
| `test_pipelines.py` | 14 | Digital PDF text layer; OCR fallback for a scanned PDF; image OCR (PNG, JPG, TIFF); XLSX, XLS, CSV; a workbook with several sheets; corrupt PDF and image fail cleanly; empty file, unknown type and a disguised file (wrong extension) are refused. |
| `test_extraction_validation.py` | 71 | See the breakdown below. |
| `test_llm_settings.py` | 39 | Each LLM provider (OpenAI-compatible, Anthropic, Gemini, Ollama): request format, retries, errors. API keys never leak and are never sent to the wrong provider or a custom URL; saved keys are encrypted. Unsafe base URLs (cloud metadata, `javascript:`, embedded passwords) are refused. |
| `test_api_integration.py` | 14 | Needs the running stack. Health and auth; upload → processing → result; page viewer; refused files; a corrupt file fails and can be reprocessed; corrections are checked and recorded in the history; approval; delete; list, filter and stats; keyword, semantic and hybrid search, including typos and invoice numbers; LLM settings; cross-verification (PDF vs CSV, both modes). |
| **Total** | **138** | 124 unit tests + 14 integration tests |

Breakdown of `test_extraction_validation.py`:

| Area | Tests | Examples |
|---|---:|---|
| Reading numbers, dates, currency | 30 | `1.234,56`, `(45.00)` as negative, `inf`/`nan` treated as unreadable, five date formats |
| Rules-based extraction | 5 | All fields found; subtotal not mistaken for total; missing fields stay empty; several invoices in one file |
| Validation | 9 | Total, subtotal and line-item mismatches; rounding tolerance; missing fields; negative, future-dated and bad-currency values; duplicates; low confidence sends a record to review |
| Cross-verification | 16 | Agree, disagree, missing on one side; number formatting ignored; supplier spelling is a warning; OCR one-character slip; sequential numbers not paired; a number reused by another supplier |
| LLM extraction | 11 | LLM not called when rules found everything; values the LLM invents are discarded; an LLM outage is flagged, not hidden; per-document call budget |

## 4. Rerunning

- Start the stack (`docker compose up -d`) and set `API_KEY` before running the integration tests. Without
  `API_URL` they are skipped and only the 124 unit tests run.
- The integration tests upload a few small test documents. Delete them afterwards if you want a clean document
  list.
- To run the Settings test too, reset the LLM setting in the web UI (Settings > Reset) first.
- Extraction accuracy, speed and success rate are measured separately: see [EVALUATION.md](EVALUATION.md).
