"""Compare embedding models on retrieval over synthetic invoices.

Usage: python scripts/embedding_benchmark.py --docs 300 --models sentence-transformers/all-MiniLM-L6-v2 BAAI/bge-m3
Ground truth is exact (we generated the invoices). Query sets:
  invoice_no  - query is an invoice number                      (metric: hit@1)
  supplier    - "invoices from <supplier>"                      (hit@1)
  item_en     - English paraphrase of a line-item description   (P@10, MRR)
  item_bn     - the same concepts written in Bangla             (P@10, MRR)
A document is relevant to an item query if it contains that line item.
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from faker import Faker  # noqa: E402
from generate_dataset import ITEMS, make_invoice  # noqa: E402

CHUNK = 1500  # same truncation the app uses

ITEM_QUERIES_EN = {
    "Laptop stand": "desk riser for a notebook computer",
    "USB-C cable": "charging cord for phone",
    "Consulting hour": "professional advisory services billed hourly",
    "Printer toner": "ink cartridge for office printer",
    "Office chair": "seat for employees at their desk",
    "Cloud hosting": "remote server infrastructure rental",
    "Software licence": "permission to use a computer program",
    "Monitor": "computer display screen",
    "Keyboard": "typing input device",
    "Maintenance fee": "service upkeep charge",
}
ITEM_QUERIES_BN = {  # hand-written Bangla equivalents of the English paraphrases
    "Laptop stand": "ল্যাপটপ রাখার স্ট্যান্ড",
    "USB-C cable": "ফোন চার্জ করার তার",
    "Consulting hour": "ঘণ্টা হিসাবে পরামর্শ সেবা",
    "Printer toner": "প্রিন্টারের কালির কার্টিজ",
    "Office chair": "অফিসে বসার চেয়ার",
    "Cloud hosting": "ক্লাউড সার্ভার ভাড়া",
    "Software licence": "সফটওয়্যার ব্যবহারের অনুমতি",
    "Monitor": "কম্পিউটারের পর্দা",
    "Keyboard": "টাইপ করার কিবোর্ড",
    "Maintenance fee": "রক্ষণাবেক্ষণ ফি",
}


def doc_text(inv: dict) -> str:
    lines = ["INVOICE", f"Invoice No: {inv['invoice_number']}", f"Date: {inv['invoice_date']}",
             f"From: {inv['supplier_name']}", f"Bill To: {inv['customer_name']}", f"Currency: {inv['currency']}",
             "Description   Qty   Unit Price   Amount"]
    lines += [f"{i['description']}   {i['quantity']}   {i['unit_price']:.2f}   {i['amount']:.2f}"
              for i in inv["line_items"]]
    lines += [f"Subtotal   {inv['subtotal']:.2f}", f"Tax   {inv['tax']:.2f}", f"Total   {inv['total']:.2f}"]
    return "\n".join(lines)


def score(enc, docs, invs, D=None):
    """Retrieval metrics for any encoder `enc(list[str]) -> ndarray (n, dim), L2-normalised`."""
    if D is None:
        D = enc([d[:CHUNK] for d in docs])
    res = {"dim": int(D.shape[1])}

    def rank(q):
        return np.argsort(-(D @ enc([q])[0]))

    rng = random.Random(1)
    sample = rng.sample(range(len(invs)), min(40, len(invs)))
    res["invoice_no_hit@1"] = round(float(np.mean([rank(invs[i]["invoice_number"])[0] == i for i in sample])), 3)
    res["supplier_hit@1"] = round(float(np.mean(
        [rank(f"invoices from {invs[i]['supplier_name']}")[0] == i for i in sample])), 3)
    for key, queries in (("item_en", ITEM_QUERIES_EN), ("item_bn", ITEM_QUERIES_BN)):
        p10, mrr, base = [], [], []
        for item, q in queries.items():
            rel = np.array([any(li["description"] == item for li in inv["line_items"]) for inv in invs])
            order = rank(q)
            p10.append(rel[order[:10]].mean())
            first = np.argmax(rel[order]) + 1 if rel[order].any() else None
            mrr.append(1 / first if first else 0)
            base.append(rel.mean())
        res[f"{key}_P@10"] = round(float(np.mean(p10)), 3)
        res[f"{key}_MRR"] = round(float(np.mean(mrr)), 3)
        res[f"{key}_random_P@10"] = round(float(np.mean(base)), 3)
    return res


def make_corpus(n: int, seed: int = 5):
    rng, fake = random.Random(seed), Faker()
    Faker.seed(seed)
    invs = [make_invoice(fake, rng, i) for i in range(1, n + 1)]
    return [doc_text(i) for i in invs], invs


def evaluate(model_name: str, docs, invs, threads: int):
    import torch
    from sentence_transformers import SentenceTransformer
    torch.set_num_threads(threads)
    t = time.time()
    model = SentenceTransformer(model_name)
    load_s = time.time() - t
    enc = lambda xs: model.encode(xs, batch_size=16, normalize_embeddings=True)  # noqa: E731
    t = time.time()
    D = enc([d[:CHUNK] for d in docs])
    per_doc_ms = (time.time() - t) / len(docs) * 1000
    return {"model": model_name, "load_s": round(load_s, 1), "encode_ms_per_doc": round(per_doc_ms, 1),
            **score(enc, docs, invs, D)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs", type=int, default=300)
    ap.add_argument("--models", nargs="+", default=["sentence-transformers/all-MiniLM-L6-v2", "BAAI/bge-m3"])
    ap.add_argument("--threads", type=int, default=4)
    a = ap.parse_args()
    docs, invs = make_corpus(a.docs)
    out = [evaluate(m, docs, invs, a.threads) for m in a.models]
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
