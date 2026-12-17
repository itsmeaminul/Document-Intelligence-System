"""Measure cross-verification (PDF/image vs Excel) detection rate against the live API.

Side A = real uploaded invoice files (PDF/PNG/JPG/TIFF, OCR where needed).
Side B = a spreadsheet built from the ground truth with one deliberately injected fault per invoice
(or none), plus a few invoices that exist only in the sheet. Because the fault is known, each row of
the /verify answer can be scored. Side-A extraction errors count against the result (end to end).

  API_URL=http://localhost:8000 API_KEY=... python scripts/evaluate_crossverify.py data/eval2 [--n 60] [--seed 5]
"""
import argparse, collections, json, os, random, time
from datetime import date, timedelta
from pathlib import Path

import httpx
import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("dataset")
ap.add_argument("--n", type=int, default=60)
ap.add_argument("--seed", type=int, default=5)
ap.add_argument("--out", default="docs/crossverify.json")
args = ap.parse_args()

ds = Path(args.dataset)
labels = json.loads((ds / "labels.json").read_text())
rng = random.Random(args.seed)
c = httpx.Client(base_url=os.environ.get("API_URL", "http://localhost:8000"),
                 headers={"X-API-Key": os.environ.get("API_KEY", "")}, timeout=120)

# single-invoice, non-corrupt files with unique invoice numbers
cands = [(f, v[0]) for f, v in sorted(labels.items()) if isinstance(v, list) and len(v) == 1 and (ds / f).exists()
         and not f.startswith(("corrupt", "invoices"))]
seen, files = set(), []
for f, inv in cands:
    if inv["invoice_number"] not in seen:
        seen.add(inv["invoice_number"]); files.append((f, inv))
rng.shuffle(files)
files = files[: args.n]
quality = lambda f: next((q for q in ("poor", "medium", "clean", "digital") if q in f), "other")  # noqa: E731

FAULTS = ["none"] * 6 + ["total", "tax", "subtotal", "date", "currency", "line_removed", "missing_in_b"]
CUR = ["USD", "EUR", "GBP", "BDT"]
plan, rows_b = {}, []
for f, inv in files:
    fault = rng.choice(FAULTS)
    if fault == "line_removed" and len(inv["line_items"]) < 2:
        fault = "total"
    p = {k: inv[k] for k in ("invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total")}
    items = list(inv["line_items"])
    if fault == "total": p["total"] = round(p["total"] + rng.randint(1, 500), 2)
    elif fault == "tax": p["tax"] = round((p["tax"] or 0) + rng.randint(1, 50), 2)
    elif fault == "subtotal": p["subtotal"] = round(p["subtotal"] + rng.randint(1, 500), 2)
    elif fault == "date": p["invoice_date"] = str(date.fromisoformat(p["invoice_date"]) + timedelta(days=rng.randint(1, 30)))
    elif fault == "currency": p["currency"] = rng.choice([x for x in CUR if x != p["currency"]])
    elif fault == "line_removed": items.pop(rng.randrange(len(items)))
    plan[inv["invoice_number"]] = {"file": f, "fault": fault, "quality": quality(f)}
    if fault == "missing_in_b":
        continue
    for li in items:
        rows_b.append({"Inv #": inv["invoice_number"], "Invoice Date": p["invoice_date"], "Vendor": p["supplier_name"],
                       "Customer": p["customer_name"], "Ccy": p["currency"], "Item": li["description"],
                       "Quantity": li["quantity"], "Rate": li["unit_price"], "Line Total": li["amount"],
                       "Net": p["subtotal"], "VAT": p["tax"], "Grand Total": p["total"]})
extra = []
for i in range(5):                                   # invoices that only exist in the sheet
    n = f"INV-EXTRA-{i:03d}"; extra.append(n)
    rows_b.append({"Inv #": n, "Invoice Date": "2025-06-01", "Vendor": "Extra Supplier", "Customer": "Extra Customer",
                   "Ccy": "USD", "Item": "Consulting", "Quantity": 1, "Rate": 100.0, "Line Total": 100.0,
                   "Net": 100.0, "VAT": 0.0, "Grand Total": 100.0})
    plan[n] = {"file": None, "fault": "only_in_b", "quality": "n/a"}
sheet = ds / f"_crossverify_{args.seed}.xlsx"
pd.DataFrame(rows_b).to_excel(sheet, index=False)

def upload(path):
    with open(path, "rb") as fh:
        r = c.post("/documents", files=[("files", (f"cv{int(time.time())}_{path.name}", fh))])
    return r.json()["results"][0]["id"]

t0 = time.time()
ids = {f: upload(ds / f) for f, _ in files}
sheet_id = upload(sheet)
pending = set(ids.values()) | {sheet_id}
while pending and time.time() - t0 < 1800:
    for d in list(pending):
        if c.get(f"/documents/{d}/status").json()["status"] not in ("queued", "processing"):
            pending.discard(d)
    time.sleep(3)
print(f"processed {len(ids)} invoice files + 1 sheet in {time.time() - t0:.0f}s; still pending: {len(pending)}")

res = c.post("/verify", json={"group_a": list(ids.values()), "group_b": [sheet_id]}).json()
byinv = {r["invoice_number"]: r for r in res["rows"]}
FIELD = {"total": "total", "tax": "tax", "subtotal": "subtotal", "date": "invoice_date",
         "currency": "currency", "line_removed": "line_items"}

stats = collections.defaultdict(lambda: [0, 0])      # kind -> [detected, total]
by_quality = collections.defaultdict(lambda: [0, 0])  # clean invoices only: [false alarms, total]
misses, false_alarms = [], []
for inv_no, p in plan.items():
    r = byinv.get(inv_no)
    status, diffs = (r["status"], {d["field"] for d in r["diffs"]}) if r else ("absent", set())
    f = p["fault"]
    if f == "none":
        by_quality[p["quality"]][1] += 1
        stats["clean (no fault)"][1] += 1
        if status == "match":
            stats["clean (no fault)"][0] += 1               # correctly reported as consistent
        else:
            by_quality[p["quality"]][0] += 1
            false_alarms.append({"invoice": inv_no, "file": p["file"], "status": status, "diffs": r and r["diffs"]})
        continue
    ok = (status == "only_a") if f == "missing_in_b" else (status == "only_b") if f == "only_in_b" \
        else (status == "mismatch" and FIELD[f] in diffs)
    stats[f][1] += 1
    stats[f][0] += ok
    if not ok:
        misses.append({"invoice": inv_no, "file": p["file"], "fault": f, "status": status,
                       "diffs": r and r["diffs"]})

faulty = [(d, t) for k, (d, t) in stats.items() if k != "clean (no fault)"]
det, tot = sum(d for d, _ in faulty), sum(t for _, t in faulty)
cl = stats["clean (no fault)"]
out = {"files": len(ids), "invoices_scored": len(plan), "faults_injected": tot, "faults_detected": det,
       "detection_rate_pct": round(100 * det / max(tot, 1), 1),
       "clean_invoices": cl[1], "clean_reported_consistent": cl[0],
       "false_alarm_rate_pct": round(100 * (cl[1] - cl[0]) / max(cl[1], 1), 1),
       "by_fault": {k: {"detected": d, "total": t, "pct": round(100 * d / t, 1)} for k, (d, t) in sorted(stats.items())},
       "false_alarms_by_quality": {k: {"false_alarms": a, "clean": t} for k, (a, t) in sorted(by_quality.items())},
       "misses": misses, "false_alarms": false_alarms, "seed": args.seed}
Path(args.out).write_text(json.dumps(out, indent=2))
print(json.dumps({k: v for k, v in out.items() if k not in ("misses", "false_alarms")}, indent=2))
print(f"misses: {len(misses)}  false alarms: {len(false_alarms)}  -> {args.out}")
