# Walkthrough script (≈ 8 minutes)

Record with any screen recorder. Have `docker compose up -d` running and a sample set generated:
`python scripts/generate_dataset.py --out data/sample --count 20 --seed 1`.

1. **Intro (0:00)**: the problem (manual extraction/verification of thousands of documents) and the architecture
   diagram from the README.
2. **Upload with preview (0:45)**: open http://localhost:3000, drop 8–10 files from `data/sample` including one
   `corrupt_*` and one `.txt`. Show thumbnails, click a PDF and a CSV to preview, note the red badge on the bad
   files ("Unsupported file type"), remove one with ✕, click **Upload**.
3. **Progress (2:00)**: status tiles and progress bars while the worker runs; open the timeline of one document
   (stage durations: extract_text, index_text, extract_fields, validate).
4. **Extraction and review (3:00)**: open a scanned invoice: fields with source (rules / gemini) and confidence;
   show a `needs review` document, read its validation issue (e.g. `line_amount_mismatch`), correct the value,
   save, and show the issue clear and the status change.
5. **Failure and reprocess (4:30)**: the corrupt file's short error; press **Retry failed**.
6. **Search (5:00)**: keyword (`Duncan`), semantic (`ink cartridge for office printer`), Bangla
   (`প্রিন্টারের কালির কার্টিজ`), then add filters (currency, min total).
7. **Cross-verification (6:15)**: in `http://localhost:8000/docs` call `POST /verify` with a PDF group and a
   spreadsheet group; show the mismatch/missing report.
8. **Tests and evaluation (7:00)**: run `pytest`, then open `docs/EVALUATION.md` and read the headline numbers and
   the limitations (synthetic data, OCR name errors, embedding time on 1000 pages).
9. **AI disclosure (7:45)**: mention `docs/AI_DISCLOSURE.md`.
