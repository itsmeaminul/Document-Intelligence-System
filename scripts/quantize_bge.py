"""int8 dynamic quantisation of the BGE-M3 ONNX model, and a fair fp32-vs-int8 comparison.

  python scripts/quantize_bge.py quantize --out /models/model_int8.onnx
  EMBEDDING_ONNX_FILE=            python scripts/quantize_bge.py eval --tag fp32 --dump /tmp/fp32.npy
  EMBEDDING_ONNX_FILE=/models/model_int8.onnx python scripts/quantize_bge.py eval --tag int8 --dump /tmp/int8.npy
  python scripts/quantize_bge.py compare /tmp/fp32.npy /tmp/int8.npy
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

PARITY_TEXTS = [
    "Invoice No: INV-2025-00001 From: Acme Ltd Bill To: Globex Corp Total 28.05 USD",
    "ইনভয়েস নম্বর INV-2025-00002, সরবরাহকারী: রহমান ট্রেডার্স, মোট ১২,৫০০ টাকা",
    "Printer toner 14 379.26 5309.64 Subtotal 5309.64 Tax 0.00 Total 5309.64",
    "ক্লাউড সার্ভার ভাড়া এবং রক্ষণাবেক্ষণ ফি",
    "Consulting hour 12 85.00 1020.00 Maintenance fee 1 250.00 250.00",
    "ল্যাপটপ রাখার স্ট্যান্ড এবং কিবোর্ড",
]


def cmd_quantize(a):
    from tools.quantize_bge_onnx import quantize
    t = quantize(str(Path(a.out).parent), gather=a.gather, per_channel=a.per_channel)
    t.rename(a.out) if str(t) != a.out else None
    print(f"wrote {a.out} ({Path(a.out).stat().st_size / 1e6:.0f} MB)")


def cmd_eval(a):
    from app import embeddings
    from embedding_benchmark import make_corpus, score
    docs, invs = make_corpus(a.docs)
    enc = lambda xs: np.array(embeddings.embed(xs), dtype=np.float32)  # noqa: E731
    t = time.time(); enc(["warm up"]); load_s = time.time() - t
    # speed: same texts, 3 repeats, take the median
    times = []
    for _ in range(3):
        t = time.time(); enc(docs[:48]); times.append((time.time() - t) / 48 * 1000)
    D = enc([d[:1500] for d in docs])
    res = {"tag": a.tag, "onnx_file": os.environ.get("EMBEDDING_ONNX_FILE") or "fp32 (official)",
           "threads": int(os.environ.get("EMBEDDING_THREADS", 4)), "load_s": round(load_s, 1),
           "encode_ms_per_doc_median": round(sorted(times)[1], 1), **score(enc, docs, invs, D)}
    if a.dump:
        np.save(a.dump, enc(PARITY_TEXTS))
    print(json.dumps(res, indent=2))


def cmd_compare(a):
    x, y = np.load(a.a), np.load(a.b)
    cos = (x * y).sum(1) / (np.linalg.norm(x, axis=1) * np.linalg.norm(y, axis=1))
    print(json.dumps({"cosine_per_text": [round(float(c), 5) for c in cos],
                      "min": round(float(cos.min()), 5), "mean": round(float(cos.mean()), 5)}, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    q = sp.add_parser("quantize"); q.add_argument("--out", required=True); q.add_argument("--per-channel", action="store_true"); q.add_argument("--gather", action="store_true", help="also quantise the embedding table")
    e = sp.add_parser("eval"); e.add_argument("--tag", required=True); e.add_argument("--docs", type=int, default=150); e.add_argument("--dump")
    c = sp.add_parser("compare"); c.add_argument("a"); c.add_argument("b")
    args = ap.parse_args()
    {"quantize": cmd_quantize, "eval": cmd_eval, "compare": cmd_compare}[args.cmd](args)
