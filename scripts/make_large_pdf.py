"""Build one ~1000-page PDF (mostly digital pages, some scanned) with ground truth, for the scale test.

Uses layouts 0 and 1 only, whose fields the rules extractor handles, so the run measures the
pipeline itself (text, OCR, embeddings, validation, DB) and not the LLM's rate limit.
Usage: python scripts/make_large_pdf.py --out data/large --pages 1000 --scanned-every 10
"""
import argparse
import json
import random
import sys
from pathlib import Path

import cv2
import fitz
from faker import Faker

sys.path.insert(0, str(Path(__file__).parent))
from generate_dataset import degrade, make_invoice, rasterise, render_pdf  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/large")
    ap.add_argument("--pages", type=int, default=1000)
    ap.add_argument("--scanned-every", type=int, default=10)
    ap.add_argument("--seed", type=int, default=11)
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    rng, fake = random.Random(a.seed), Faker(); Faker.seed(a.seed)
    doc, truth = fitz.open(), []
    for n in range(1, a.pages + 1):
        inv = make_invoice(fake, rng, n)
        inv["line_items"] = inv["line_items"][:5]
        from decimal import Decimal
        sub = sum(Decimal(str(i["amount"])) for i in inv["line_items"])
        inv["subtotal"] = float(sub); inv["tax"] = round(float(sub) * 0.1, 2); inv["total"] = round(float(sub) * 1.1, 2)
        tpl = rng.choice([0, 1])
        inv["_template"] = tpl
        pdf = render_pdf(inv, tpl)
        if n % a.scanned_every == 0:           # a scanned page: rasterise, degrade a little, embed as JPEG
            img = degrade(rasterise(pdf), rng, "medium")
            ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
            page = doc.new_page(width=595, height=842)
            page.insert_image(page.rect, stream=jpg.tobytes())
            inv["_scanned"] = True
        else:
            src = fitz.open(stream=pdf, filetype="pdf")
            doc.insert_pdf(src)
        truth.append(inv)
    doc.save(out / "large_invoices.pdf", deflate=True)
    (out / "labels.json").write_text(json.dumps({"large_invoices.pdf": truth}))
    print(f"{a.pages} pages, {(out / 'large_invoices.pdf').stat().st_size / 1e6:.1f} MB, "
          f"{sum(1 for t in truth if t.get('_scanned'))} scanned")


if __name__ == "__main__":
    main()
