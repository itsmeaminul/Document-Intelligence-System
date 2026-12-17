"""Check ONNX BGE-M3 against the PyTorch reference (sentence-transformers) and time both.
Run inside an image that has torch + sentence-transformers + onnxruntime."""
import sys, time
sys.path.insert(0, "/work/backend")
import numpy as np
from app import embeddings

texts = [
    "Invoice No: INV-2025-00001 From: Acme Ltd Bill To: Globex Corp Total 28.05 USD",
    "ইনভয়েস নম্বর INV-2025-00002, সরবরাহকারী: রহমান ট্রেডার্স, মোট ১২,৫০০ টাকা",
    "Printer toner 14 379.26 5309.64 Subtotal 5309.64 Tax 0.00 Total 5309.64",
    "ক্লাউড সার্ভার ভাড়া এবং রক্ষণাবেক্ষণ ফি",
] * 8

t = time.time(); embeddings.embed(texts[:1]); print("onnx load+first", round(time.time() - t, 1), "s")
t = time.time(); onnx = np.array(embeddings.embed(texts)); onnx_ms = (time.time() - t) / len(texts) * 1000

import torch
from sentence_transformers import SentenceTransformer
torch.set_num_threads(4)
t = time.time(); m = SentenceTransformer("BAAI/bge-m3"); m.max_seq_length = 512; print("torch load", round(time.time() - t, 1), "s")
m.encode(texts[:1])
t = time.time(); ref = m.encode(texts, batch_size=16, normalize_embeddings=True); torch_ms = (time.time() - t) / len(texts) * 1000

cos = (onnx * ref).sum(1)
print(f"cosine(onnx, torch): min={cos.min():.5f} mean={cos.mean():.5f}")
print(f"ms/text  onnx={onnx_ms:.1f}  torch={torch_ms:.1f}  speedup={torch_ms/onnx_ms:.2f}x")
