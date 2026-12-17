"""Upload the ~1000-page PDF, watch it process, and score it against ground truth."""
import json, os, re, subprocess, sys, time
from pathlib import Path
import httpx

ds = Path(sys.argv[1] if len(sys.argv) > 1 else "data/large")
truth = json.loads((ds / "labels.json").read_text())["large_invoices.pdf"]
c = httpx.Client(base_url=os.environ.get("API_URL", "http://localhost:8000"),
                 headers={"X-API-Key": os.environ.get("API_KEY", "")}, timeout=300)

t0 = time.time()
r = c.post("/documents", files=[("files", (f"large{int(t0)}.pdf", (ds / "large_invoices.pdf").read_bytes()))]).json()["results"][0]
print("upload", round(time.time() - t0, 1), "s", r.get("id"), r.get("error", ""))
doc, peak_mb = r["id"], 0.0
last = ""
while True:
    st = c.get(f"/documents/{doc}/status").json()
    done = [e["stage"] for e in st["events"] if e["status"] == "ok"]
    mem = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", "document-intelligence-system-worker-1"],
                         capture_output=True, text=True).stdout.split("/")[0].strip()
    m = re.match(r"([\d.]+)(GiB|MiB)", mem)
    if m:
        peak_mb = max(peak_mb, float(m[1]) * (1024 if m[2] == "GiB" else 1))
    line = f"{int(time.time() - t0):5d}s status={st['status']} stages_done={done} worker_mem={mem}"
    if line != last:
        print(line, flush=True); last = line
    if st["status"] not in ("queued", "processing"):
        break
    time.sleep(10)
total = time.time() - t0
events = {e["stage"]: e["duration_ms"] for e in st["events"] if e["status"] == "ok"}
res = c.get(f"/documents/{doc}/result").json()
exs = res["extractions"]
by_num = {e["data"].get("invoice_number"): e for e in exs}

def ok(f, got, want):
    if got in (None, ""): return False
    if f in ("subtotal", "tax", "total"):
        try: return abs(float(got) - float(want)) <= 0.01
        except Exception: return False
    return re.sub(r"\s+", " ", str(got)).strip().lower() == re.sub(r"\s+", " ", str(want)).strip().lower()

F = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]
tot = {"all": [0, 0], "digital": [0, 0], "scanned": [0, 0]}
found = {"digital": [0, 0], "scanned": [0, 0]}
for gt in truth:
    kind = "scanned" if gt.get("_scanned") else "digital"
    e = by_num.get(gt["invoice_number"])
    found[kind][1] += 1; found[kind][0] += int(e is not None)
    for f in F:
        good = e is not None and ok(f, e["data"].get(f), gt[f])
        for k in ("all", kind):
            tot[k][1] += 1; tot[k][0] += int(good)
rev = sum(1 for e in exs if e["needs_review"])
out = {
    "pages": len(truth), "status": st["status"], "total_seconds": round(total, 1),
    "seconds_per_page": round(total / len(truth), 2), "stage_ms": events,
    "peak_worker_memory_mb": round(peak_mb),
    "invoices_extracted": len(exs), "invoices_expected": len(truth),
    "invoice_found_pct": {k: round(100 * v[0] / v[1], 1) for k, v in found.items()},
    "field_accuracy_pct": {k: round(100 * v[0] / v[1], 1) for k, v in tot.items() if v[1]},
    "extractions_flagged_for_review": rev,
}
print(json.dumps(out, indent=2))
Path("docs").mkdir(exist_ok=True)
Path("docs/large_run.json").write_text(json.dumps(out, indent=2))
