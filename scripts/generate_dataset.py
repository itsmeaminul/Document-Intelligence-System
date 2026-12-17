"""Generate a synthetic labelled invoice dataset with exact ground truth.

Usage: python scripts/generate_dataset.py --out data/dataset --count 30 --seed 42
Writes files plus data/dataset/labels.json mapping filename -> ground-truth invoice(s).
Formats: digital PDF, scanned PDF (rasterised+degraded), PNG/JPG/TIFF (degraded),
XLSX, XLS, CSV, and a few deliberately corrupt files (label: null).
"""
import argparse
import io
import json
import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import cv2
import fitz
import numpy as np
import pandas as pd
from faker import Faker
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

CURRENCIES = [("USD", "$"), ("EUR", "EUR "), ("GBP", "GBP "), ("BDT", "BDT ")]
ITEMS = ["Laptop stand", "USB-C cable", "Consulting hour", "Printer toner", "Office chair",
         "Cloud hosting", "Software licence", "Monitor", "Keyboard", "Maintenance fee"]


def money(x) -> Decimal:
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def make_invoice(fake: Faker, rng: random.Random, n: int) -> dict:
    cur, _ = rng.choice(CURRENCIES)
    items = []
    for _ in range(rng.randint(1, 6)):
        qty = rng.randint(1, 20)
        price = money(rng.uniform(5, 900))
        items.append({"description": rng.choice(ITEMS), "quantity": qty,
                      "unit_price": float(price), "amount": float(money(price * qty))})
    subtotal = money(sum(Decimal(str(i["amount"])) for i in items))
    rate = rng.choice([0, 5, 10, 15])
    tax = money(subtotal * rate / 100)
    d = date(2025, 1, 1) + timedelta(days=rng.randint(0, 600))
    return {
        "invoice_number": f"INV-{2025}-{n:05d}",
        "invoice_date": d.isoformat(),
        "supplier_name": fake.company(),
        "customer_name": fake.company(),
        "subtotal": float(subtotal), "tax": float(tax), "total": float(subtotal + tax),
        "currency": cur, "line_items": items,
    }


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LONG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]
SYMBOL = {"USD": "$", "EUR": "EUR ", "GBP": "GBP ", "BDT": "BDT "}


def fmt_date(iso: str, tpl: int) -> str:
    y, m, d = (int(x) for x in iso.split("-"))
    return [iso, f"{d:02d} {MONTHS[m-1]} {y}", f"{d:02d}/{m:02d}/{y}", f"{LONG_MONTHS[m-1]} {d}, {y}"][tpl]


def fmt_money(v: float, tpl: int, cur: str) -> str:
    if tpl == 0:
        return f"{v:.2f}"
    if tpl == 1:
        return f"{SYMBOL[cur].strip() if cur == 'USD' else cur} {v:,.2f}".replace("  ", " ")
    return f"{v:,.2f}"


# Four layouts with different labels, date/number formats and a header-only supplier (tpl 3).
TEMPLATES = [
    dict(num="Invoice No", date="Date", sup="From", cust="Bill To", cur="Currency", cols=("Description", "Qty", "Unit Price", "Amount"),
         sub="Subtotal", tax="Tax", tot="Total", show_cur=True),
    dict(num="Invoice #", date="Issue Date", sup="Vendor", cust="Customer", cur="Currency", cols=("Item", "Quantity", "Rate", "Total"),
         sub="Sub-total", tax="VAT", tot="Grand Total", show_cur=True),
    dict(num="Inv No.", date="Date of issue", sup="Sold by", cust="Billed to", cur=None, cols=("Description", "Qty", "Price", "Line Total"),
         sub="Subtotal", tax="Tax", tot="Amount Due", show_cur=False),
    dict(num="Invoice Number", date="Invoice Date", sup=None, cust="Bill To", cur="Currency", cols=("Product", "Units", "Unit Cost", "Amount"),
         sub="Subtotal", tax="Tax", tot="Total Due", show_cur=True),
]


def render_pdf(inv: dict, tpl: int = 0) -> bytes:
    t, cur = TEMPLATES[tpl], inv["currency"]
    money = lambda v: fmt_money(v, tpl if tpl != 1 else 1, cur)  # noqa: E731
    if tpl == 2:  # code prefix instead of a Currency line
        money = lambda v: f"{cur} {v:,.2f}"  # noqa: E731
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    y = h - 60
    if t["sup"] is None:   # supplier appears only as a letterhead
        c.setFont("Helvetica-Bold", 16); c.drawString(50, y, inv["supplier_name"]); y -= 26
    c.setFont("Helvetica-Bold", 18); c.drawString(50, y, "INVOICE"); y -= 30
    c.setFont("Helvetica", 11)
    head = [f"{t['num']}: {inv['invoice_number']}", f"{t['date']}: {fmt_date(inv['invoice_date'], tpl)}"]
    if t["sup"]:
        head.append(f"{t['sup']}: {inv['supplier_name']}")
    head.append(f"{t['cust']}: {inv['customer_name']}")
    if t["cur"]:
        head.append(f"{t['cur']}: {cur}")
    for line in head:
        c.drawString(50, y, line); y -= 18
    y -= 12
    c.setFont("Helvetica-Bold", 11)
    for x, col in zip((50, 300, 360, 460), t["cols"]):
        c.drawString(x, y, col)
    y -= 18
    c.setFont("Helvetica", 11)
    for it in inv["line_items"]:
        c.drawString(50, y, it["description"]); c.drawString(300, y, str(it["quantity"]))
        c.drawString(360, y, money(it["unit_price"])); c.drawString(460, y, money(it["amount"]))
        y -= 16
    y -= 14
    for label, k in ((t["sub"], "subtotal"), (t["tax"], "tax"), (t["tot"], "total")):
        c.drawString(360, y, label); c.drawString(460, y, money(inv[k])); y -= 16
    c.save()
    return buf.getvalue()


def rasterise(pdf_bytes: bytes, dpi=200) -> np.ndarray:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pix = doc[0].get_pixmap(dpi=dpi)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def degrade(img: np.ndarray, rng: random.Random, level: str) -> np.ndarray:
    """level: clean | medium | poor"""
    if level == "clean":
        return img
    h, w = img.shape[:2]
    angle = rng.uniform(-3, 3) if level == "medium" else rng.uniform(-7, 7)
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    img = cv2.warpAffine(img, m, (w, h), borderValue=(255, 255, 255))
    k = 3 if level == "medium" else 5
    img = cv2.GaussianBlur(img, (k, k), 0)
    noise = np.random.default_rng(rng.randint(0, 10**6)).normal(
        0, 8 if level == "medium" else 22, img.shape)
    img = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    if level == "poor":
        img = cv2.resize(img, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)
    return img


def write_sheet(invs: list[dict], path: Path, fmt: str, variant: int = 0):
    rows = []
    for inv in invs:
        for it in inv["line_items"]:
            rows.append({"Invoice Number": inv["invoice_number"], "Date": inv["invoice_date"],
                         "Supplier": inv["supplier_name"], "Customer": inv["customer_name"],
                         "Currency": inv["currency"], "Description": it["description"],
                         "Qty": it["quantity"], "Unit Price": it["unit_price"],
                         "Amount": it["amount"], "Subtotal": inv["subtotal"],
                         "Tax": inv["tax"], "Total": inv["total"]})
    df = pd.DataFrame(rows)
    if variant == 1:  # alternative real-world headers
        df = df.rename(columns={"Invoice Number": "Inv #", "Date": "Invoice Date", "Supplier": "Vendor", "Currency": "Ccy",
                                "Description": "Item", "Qty": "Quantity", "Unit Price": "Rate", "Amount": "Line Total",
                                "Subtotal": "Net", "Tax": "VAT", "Total": "Grand Total"})
    if fmt == "csv":
        df.to_csv(path, index=False)
    elif fmt == "xlsx":
        with pd.ExcelWriter(path, engine="openpyxl") as xw:
            df.to_excel(xw, sheet_name="Invoices", index=False)
            pd.DataFrame({"note": ["second sheet, ignore"]}).to_excel(xw, sheet_name="Notes", index=False)
    else:  # xls
        import xlwt  # pandas >= 2.x no longer writes .xls itself
        wb = xlwt.Workbook()
        ws = wb.add_sheet("Invoices")
        for j, col in enumerate(df.columns):
            ws.write(0, j, col)
        for i, row in enumerate(df.itertuples(index=False), start=1):
            for j, v in enumerate(row):
                ws.write(i, j, v)
        wb.save(str(path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/dataset")
    ap.add_argument("--count", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--layouts", choices=["single", "varied"], default="varied")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(a.seed); Faker.seed(a.seed); fake = Faker()
    labels: dict = {}
    sheet_invs: list[dict] = []

    kinds = ["pdf_digital", "pdf_scan", "png", "jpg", "tiff"]
    for n in range(1, a.count + 1):
        inv = make_invoice(fake, rng, n)
        kind = kinds[(n - 1) % len(kinds)]
        level = rng.choice(["clean", "medium", "poor"])
        tpl = rng.randrange(4) if a.layouts == "varied" else 0
        inv["_template"] = tpl
        pdf = render_pdf(inv, tpl)
        stem = f"inv_{n:03d}_{kind}" + ("" if kind == "pdf_digital" else f"_{level}")
        if kind == "pdf_digital":
            name = stem + ".pdf"; (out / name).write_bytes(pdf)
        else:
            img = degrade(rasterise(pdf), rng, level)
            if kind == "pdf_scan":
                name = stem + ".pdf"
                ok, png = cv2.imencode(".png", img)
                d = fitz.open(); p = d.new_page(width=595, height=842)
                p.insert_image(p.rect, stream=png.tobytes()); d.save(out / name)
            else:
                ext = {"png": "png", "jpg": "jpg", "tiff": "tiff"}[kind]
                name = f"{stem}.{ext}"
                Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)).save(out / name)
        labels[name] = [inv]
        if n % 3 == 0:
            sheet_invs.append(inv)  # also appear in spreadsheets for cross-verification

    for fmt, variant in (("xlsx", 0), ("csv", 0), ("xls", 0), ("xlsx", 1), ("csv", 1)):
        name = f"invoices_batch.{fmt}" if variant == 0 else f"invoices_alt_headers.{fmt}"
        try:
            write_sheet(sheet_invs, out / name, fmt, variant)
            labels[name] = sheet_invs
        except Exception as e:
            print(f"skip {name}: {e}")

    # deliberately broken inputs: expected to fail gracefully (label null)
    (out / "corrupt_truncated.pdf").write_bytes(render_pdf(sheet_invs[0], 0)[:300])
    (out / "corrupt_garbage.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    (out / "corrupt_empty.xlsx").write_bytes(b"")
    for n in ("corrupt_truncated.pdf", "corrupt_garbage.png", "corrupt_empty.xlsx"):
        labels[n] = None

    (out / "labels.json").write_text(json.dumps(labels, indent=2))
    print(f"wrote {len(labels)} files to {out}")


if __name__ == "__main__":
    main()
