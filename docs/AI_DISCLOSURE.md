# AI-assisted development disclosure

## Development
This project was built with **Claude Code** (Anthropic's coding assistant, model Claude Sonnet 5.5) working in the
developer's repository over several sessions. The assistant wrote most of the source code, tests, scripts and
documentation, ran the tests and evaluations, and iterated on the results. The developer set the requirements
(the assignment brief), chose the technology direction, decided between options (e.g. Gemini free tier as the LLM,
BGE-M3 via ONNX for embeddings, keeping the model local) and reviewed outputs.

What was verified by running it (not just written): unit and API integration tests, the end-to-end evaluation on
a labelled dataset, the 1000-page run, and the embedding benchmark. What was **not** verified by a human or
automated browser: the visual appearance of the web UI (checked at HTTP/type level only).

Bugs the AI-assisted process found and fixed through measurement are listed in `PLAN.md` (progress log) and in
`docs/EVALUATION.md` §3 and §4 (e.g. lost leading characters from an OCR preprocessing step, line splitting in
digital PDFs, a 45–65 s embedding slowdown after process forking, retired Gemini model, LLM outages causing silent
errors, unbounded LLM calls on a 1000-page document).

## AI used inside the product
| Component | Model | What it does |
|---|---|---|
| Field extraction fallback | Gemini (`gemini-3.5-flash-lite`, default); also OpenAI-compatible endpoints, Claude and Ollama, selectable in the Settings page | Fills fields the rules extractor could not find. Output is schema-constrained and every value must occur in the source text. |
| Embeddings / semantic search | BAAI/bge-m3 (ONNX, runs locally) | Vector search over extracted text, English and Bangla. |
| OCR | Tesseract (not an LLM) | Text from scans and images. |

### Prompt sent to the LLM (system instruction, `backend/app/extraction/llm.py`)
```
You extract data from a single invoice. Rules:
- Use ONLY information that is literally present in the text. Never guess or infer.
- If a field is absent or you are not sure, return null for it.
- Dates must be ISO format YYYY-MM-DD. Currency must be an ISO 4217 code (e.g. USD).
- Numbers must be plain numbers without currency symbols or thousands separators.
- supplier_name is the party issuing the invoice; customer_name is the party being billed.
- line_items: one entry per purchased item; leave the list empty if there are none.
- The text may contain OCR errors; copy values exactly as they appear.
```
User turn: `Invoice text:\n\n<extracted text>`; temperature 0; JSON schema = `LLM_SCHEMA` in `extraction/schema.py`.

### Development prompts (summary of the instructions given to the coding assistant)
1. Read the assignment PDF and produce a plan; compress it to 3 days; keep the full scope.
2. No Claude API key available: find an alternative → hybrid rules + free Gemini, Ollama fallback.
3. Start Day 1/2/3: pipelines, extraction, validation, API, Celery, search, UI, evaluation.
4. Choose and compare embedding models (MiniLM vs BGE-M3), use BGE-M3 through ONNX, keep it local.
5. UI: nicer design, preview staged files before upload, short upload error messages.
6. Evaluate with measured metrics only; report limitations honestly.
7. Restore PDF-PDF / PDF-Excel cross-verification (from the assignment scenario) and make it smarter and easier to use;
   test it live with planted differences.
