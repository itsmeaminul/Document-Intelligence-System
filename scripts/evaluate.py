"""End-to-end evaluation against a running stack, using a labelled dataset from generate_dataset.py.

  python scripts/generate_dataset.py --out data/eval --count 60 --seed 2024
  API_URL=http://localhost:8000 API_KEY=... python scripts/evaluate.py --dataset data/eval --out docs/evaluation

What is measured (all numbers come from this run, nothing is assumed):
  * document success / failure rate, and whether corrupt files fail cleanly
  * field-level extraction accuracy, overall and by file kind / quality / layout / source (rules vs LLM)
  * rules-only accuracy on the same text, to show what the LLM adds
  * how often wrong extractions are flagged for manual review (and silent errors)
  * processing time per document (sum of recorded stage durations) and wall-clock throughput
"""
import argparse
import json
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.extraction.rules import extract_from_text, split_invoices  # noqa: E402
from app.pipelines import PageContent  # noqa: E402
from app.validation import REVIEW_RULES  # noqa: E402

STR_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency"]
NUM_FIELDS = ["subtotal", "tax", "total"]
FIELDS = STR_FIELDS + NUM_FIELDS


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def field_ok(f, got, want):
    if got in (None, ""):
        return False
    if f in NUM_FIELDS:
        try:
            return abs(float(got) - float(want)) <= 0.01
        except (TypeError, ValueError):
            return False
    return norm(got) == norm(want)


def lines_matched(got_items, want_items):
    pool = list(got_items or [])
    hit = 0
    for w in want_items:
        for i, g in enumerate(pool):
            try:
                if norm(g.get("description")) == norm(w["description"]) and abs(float(g["amount"]) - w["amount"]) <= 0.01 \
                        and abs(float(g["quantity"]) - w["quantity"]) <= 0.001:
                    hit += 1
                    pool.pop(i)
                    break
            except (TypeError, ValueError):
                continue
    return hit


def lines_numeric(got_items, want_items):
    """Quantity and amount right, ignoring the description text (OCR often garbles words, not numbers)."""
    pool = list(got_items or [])
    hit = 0
    for w in want_items:
        for i, g in enumerate(pool):
            try:
                if abs(float(g["amount"]) - w["amount"]) <= 0.01 and abs(float(g["quantity"]) - w["quantity"]) <= 0.001:
                    hit += 1
                    pool.pop(i)
                    break
            except (TypeError, ValueError):
                continue
    return hit


def kind_of(name):
    if "pdf_digital" in name: return "digital PDF"
    if "pdf_scan" in name: return "scanned PDF"
    if name.endswith((".png", ".jpg", ".tiff")): return "image"
    return "spreadsheet"


def quality_of(name):
    for q in ("clean", "medium", "poor"):
        if f"_{q}." in name:
            return q
    return None


def pct(a, b):
    return round(100 * a / b, 1) if b else None


def percentile(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", default="docs/evaluation")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--tag", help="re-analyse an earlier run (its filename prefix) instead of uploading again")
    a = ap.parse_args()
    ds = Path(a.dataset)
    labels = json.loads((ds / "labels.json").read_text())
    tag = f"eval{int(time.time())}_"           # isolates this run from documents already in the system
    c = httpx.Client(base_url=os.environ.get("API_URL", "http://localhost:8000"),
                     headers={"X-API-Key": os.environ.get("API_KEY", "")}, timeout=120)

    # ---- upload
    t_start = time.time()
    ids, rejected = {}, []
    names = sorted(labels)
    if a.tag:
        tag = a.tag
        offset = 0
        while True:
            page = c.get("/documents", params={"limit": 200, "offset": offset}).json()
            for d in page["items"]:
                if d["filename"].startswith(tag):
                    ids[d["filename"][len(tag):]] = d["id"]
            offset += 200
            if offset >= page["total"]:
                break
        names = [n for n in names if n in ids or labels[n] is None]
    for i in range(0, 0 if a.tag else len(names), 10):
        batch = names[i:i + 10]
        files = [("files", (tag + n, (ds / n).read_bytes())) for n in batch]
        for r in c.post("/documents", files=files).json()["results"]:
            n = r["filename"][len(tag):]
            if r["accepted"]:
                ids[n] = r["id"]
            else:
                rejected.append((n, r["error"]))
    print(f"uploaded {len(ids)} files, {len(rejected)} rejected at upload")

    # ---- wait
    pending = set(ids)
    status = {}
    while pending and time.time() - t_start < a.timeout:
        for n in list(pending):
            st = c.get(f"/documents/{ids[n]}/status").json()
            if st["status"] not in ("queued", "processing"):
                status[n] = st
                pending.discard(n)
        if pending:
            time.sleep(3)
    wall = time.time() - t_start if not a.tag else float("nan")
    if pending:
        print("TIMEOUT, unfinished:", sorted(pending))

    # ---- collect
    results = {n: c.get(f"/documents/{ids[n]}/result").json() for n in status}
    for n, r in results.items():          # page text comes from the /pages endpoints
        metas = c.get(f"/documents/{ids[n]}/pages").json().get("pages", [])
        r["pages"] = [c.get(f"/documents/{ids[n]}/pages/{m['page']}").json() for m in metas]

    # ---- document level
    valid = [n for n in names if labels[n] is not None]
    corrupt = [n for n in names if labels[n] is None]
    ok_valid = [n for n in valid if n in status and status[n]["status"] in ("completed", "needs_review")]
    failed_valid = [n for n in valid if n in status and status[n]["status"] == "failed"]
    corrupt_clean = [n for n in corrupt if (n in status and status[n]["status"] == "failed") or any(r[0] == n for r in rejected)]

    # ---- field level
    stats = defaultdict(lambda: defaultdict(lambda: [0, 0]))   # group -> field -> [correct, total]
    src_stats = defaultdict(lambda: [0, 0])                    # source -> [correct, total]
    rules_only = defaultdict(lambda: [0, 0])
    hybrid_text = defaultdict(lambda: [0, 0])                  # same docs as rules-only, hybrid result
    line_hit = defaultdict(lambda: [0, 0])
    line_num = defaultdict(lambda: [0, 0])
    wrong_flag = {"wrong": 0, "wrong_flagged": 0, "right": 0, "right_flagged": 0}
    per_invoice_wrong = []
    details = []

    def score(group_keys, f, ok):
        for g in group_keys:
            stats[g][f][1] += 1
            stats[g][f][0] += int(ok)

    for n in ok_valid:
        res = results[n]
        gts = labels[n]
        k, q, kinds = kind_of(n), quality_of(n), []
        groups = ["ALL", f"kind: {k}"] + ([f"quality: {q}"] if q else [])
        exs = {}
        for e in res["extractions"]:
            exs[norm(e["data"].get("invoice_number"))] = e
        single = len(gts) == 1 and len(res["extractions"]) == 1
        # rules-only on the stored text (same page grouping the service uses)
        rules_by_num = {}
        if k != "spreadsheet":
            pcs = [PageContent(page=p["page"], text=p["text"], method=p["method"]) for p in res["pages"]]
            rl = [extract_from_text(t) for _, t in split_invoices(pcs)]
            rules_by_num = {0: rl[0] if rl else None}
        for gt in gts:
            tpl = gt.get("_template")
            g2 = groups + ([f"layout: template {tpl}"] if tpl is not None else [])
            e = exs.get(norm(gt["invoice_number"])) or (res["extractions"][0] if single else None)
            data = e["data"] if e else {}
            wrong_any = False
            bad_fields = []
            for f in FIELDS:
                ok = field_ok(f, data.get(f), gt[f])
                if not ok:
                    bad_fields.append(f"{f}: got {data.get(f)!r} want {gt[f]!r} [{data.get('sources', {}).get(f, 'none')}]")
                score(g2, f, ok)
                wrong_any |= not ok
                if e:
                    s = data.get("sources", {}).get(f, "none")
                    src_stats[s][1] += 1
                    src_stats[s][0] += int(ok)
                if k != "spreadsheet" and rules_by_num.get(0) is not None and len(gts) == 1:
                    r = rules_by_num[0]
                    rules_only[f][1] += 1
                    rules_only[f][0] += int(field_ok(f, getattr(r, f), gt[f]))
                    hybrid_text[f][1] += 1
                    hybrid_text[f][0] += int(ok)
            lh = lines_matched(data.get("line_items"), gt["line_items"])
            ln = lines_numeric(data.get("line_items"), gt["line_items"])
            for g in g2:
                line_hit[g][0] += lh
                line_hit[g][1] += len(gt["line_items"])
                line_num[g][0] += ln
                line_num[g][1] += len(gt["line_items"])
            wrong_any |= lh < len(gt["line_items"])
            # was it flagged for manual review (ignoring duplicate_invoice, which the dataset creates on purpose)?
            flagged = bool(e) and any(
                (i["extraction_id"] == e["id"]) and (i["severity"] == "error" or i["rule"] in REVIEW_RULES)
                and i["rule"] != "duplicate_invoice" for i in res["issues"]) or not e
            key = "wrong" if wrong_any else "right"
            wrong_flag[key] += 1
            wrong_flag[key + "_flagged"] += int(flagged)
            per_invoice_wrong.append((n, wrong_any, flagged))
            if wrong_any:
                details.append({"file": n, "template": tpl, "flagged": flagged, "bad_fields": bad_fields,
                                "lines_matched": f"{lh}/{len(gt['line_items'])}",
                                "issues": [i["rule"] for i in res["issues"] if e and i["extraction_id"] == e["id"]]})

    # ---- timing (sum of recorded stage durations, i.e. real work, not queue time)
    proc_ms = defaultdict(list)
    for n, st in status.items():
        ms = sum(e["duration_ms"] or 0 for e in st["events"] if e["status"] == "ok")
        proc_ms[kind_of(n)].append(ms)
        proc_ms["ALL"].append(ms)

    # ---- report
    def acc(g, f=None):
        if f:
            c_, t_ = stats[g][f]
            return pct(c_, t_)
        c_ = sum(v[0] for v in stats[g].values()); t_ = sum(v[1] for v in stats[g].values())
        return pct(c_, t_)

    out = {
        "dataset": str(ds), "files_total": len(names), "valid_files": len(valid), "corrupt_files": len(corrupt),
        "wall_clock_s": None if a.tag else round(wall, 1),
        "throughput_docs_per_min": None if a.tag else round(len(status) / wall * 60, 1),
        "document_success_rate_pct": pct(len(ok_valid), len(valid)),
        "document_failure_rate_pct": pct(len(failed_valid), len(valid)),
        "corrupt_handled_cleanly": f"{len(corrupt_clean)}/{len(corrupt)}",
        "field_accuracy_overall_pct": acc("ALL"),
        "field_accuracy_by_field_pct": {f: acc("ALL", f) for f in FIELDS},
        "line_item_recall_pct": pct(*line_hit["ALL"]),
        "line_item_numbers_only_recall_pct": pct(*line_num["ALL"]),
        "by_group": {g: {"field_accuracy_pct": acc(g), "line_item_recall_pct": pct(*line_hit[g]),
                         "line_item_numbers_only_pct": pct(*line_num[g])}
                     for g in sorted(stats) if g != "ALL"},
        "accuracy_by_source_pct": {s: {"accuracy": pct(*v), "fields": v[1]} for s, v in src_stats.items()},
        "rules_only_vs_hybrid_on_text_docs": {
            "rules_only_pct": pct(sum(v[0] for v in rules_only.values()), sum(v[1] for v in rules_only.values())),
            "hybrid_pct": pct(sum(v[0] for v in hybrid_text.values()), sum(v[1] for v in hybrid_text.values())),
            "by_field": {f: {"rules_only": pct(*rules_only[f]), "hybrid": pct(*hybrid_text[f])} for f in FIELDS}},
        "review_flagging": {
            **wrong_flag,
            "wrong_caught_pct": pct(wrong_flag["wrong_flagged"], wrong_flag["wrong"]),
            "silent_errors": wrong_flag["wrong"] - wrong_flag["wrong_flagged"],
            "false_alarms": wrong_flag["right_flagged"],
            "invoices": wrong_flag["wrong"] + wrong_flag["right"]},
        "processing_ms": {k: {"n": len(v), "p50": percentile(v, 50), "p95": percentile(v, 95), "max": max(v)}
                          for k, v in proc_ms.items()},
        "wrong_invoices": details,
        "failed_valid_files": failed_valid, "unfinished": sorted(pending),
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out + ".json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
