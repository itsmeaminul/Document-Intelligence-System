"""BGE-M3 dense embeddings (1024-dim) via ONNX Runtime on CPU, no PyTorch needed.

Model: BAAI/bge-m3, official ONNX export, int8-quantised at image build time (tools/quantize_bge_onnx.py). Its
`sentence_embedding` output is the pooled dense vector; we L2-normalise it so that
cosine distance in pgvector equals dot product.
Failure is non-fatal: search falls back to keywords.
"""
import logging
import os
from functools import lru_cache

import numpy as np

from app.config import get_settings

log = logging.getLogger(__name__)
CHUNK_CHARS = 1500
MAX_TOKENS = 512          # bounds the cost of long pages (BGE-M3 allows 8192)
BATCH = 16


@lru_cache
def _load():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    s = get_settings()
    baked = os.path.join(s.embedding_model_dir, "model_int8.onnx")
    if os.path.exists(baked):                       # Docker image: int8 model + tokenizer baked in
        tok_path, model = os.path.join(s.embedding_model_dir, "tokenizer.json"), baked
    else:                                           # dev fallback: official fp32 export from the Hub
        from huggingface_hub import snapshot_download
        root = snapshot_download(s.embedding_model, allow_patterns=["onnx/*"])
        tok_path, model = os.path.join(root, "onnx", "tokenizer.json"), os.path.join(root, "onnx", "model.onnx")
    tok = Tokenizer.from_file(tok_path)
    tok.enable_truncation(max_length=MAX_TOKENS)
    tok.enable_padding(pad_id=tok.token_to_id("<pad>") or 1, pad_token="<pad>")

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = s.embedding_threads
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(s.embedding_onnx_file or model, opts, providers=["CPUExecutionProvider"])
    return tok, sess


def init_threads() -> None:
    """Kept for callers; thread count is fixed when the ONNX session is created."""
    _load()


def enabled() -> bool:
    return os.getenv("EMBEDDINGS", "on") != "off"


def _encode(texts: list[str]) -> np.ndarray:
    tok, sess = _load()
    # sort by length so each batch pads as little as possible, then restore order
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out = np.zeros((len(texts), get_settings().embedding_dim), dtype=np.float32)
    for start in range(0, len(order), BATCH):
        idx = order[start:start + BATCH]
        enc = tok.encode_batch([texts[i][:CHUNK_CHARS] for i in idx])
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        emb = sess.run(["sentence_embedding"], {"input_ids": ids, "attention_mask": mask})[0]
        emb = emb / np.maximum(np.linalg.norm(emb, axis=1, keepdims=True), 1e-12)
        out[idx] = emb
    return out


def embed(texts: list[str]) -> list[list[float]] | None:
    if not enabled() or not texts:
        return None
    try:
        vecs = _encode(texts)
        if vecs.shape[1] != get_settings().embedding_dim:
            log.error("embedding dim %s != configured %s; skipping", vecs.shape[1], get_settings().embedding_dim)
            return None
        return vecs.tolist()
    except Exception as e:  # model download failure, OOM, ...
        log.warning("embedding failed: %s", e)
        return None


def to_pg(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
